"""Bounded presentation of existing Resident owners, never a capability authority.

No file, device, model, registry refresh or execution I/O lives here. None of
these snapshots can be replayed as an admission or persisted as identity/memory.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re
from typing import Any, Mapping

from automation_studio.body_proprioception import BODY_PROPRIOCEPTION_SCHEMA
from automation_studio.product_run_viewmodel import PRODUCT_RUN_VIEWMODEL_SCHEMA
from automation_studio.device_health_body import HEALTH_STATES

CONVERSATION_SELF_CONTEXT_SCHEMA = "conversation_resident_self_context_v0_1"
MAX_SELF_CONTEXT_CHARS = 10_000
MAX_SELF_CONTEXT_AGE_MS = 2_000
MAX_SKILL_NAMES = 8


def _map(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _bool(value: Any) -> bool | None:
    return value if type(value) is bool else None


def _ref(value: Any) -> str:
    return "self-source:" + sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _public_name(value: Any) -> str:
    # Only the human label is relevant. Never substitute internal IDs/locators.
    text = value.strip() if isinstance(value, str) else ""
    if (not text or len(text) > 80 or any(ord(ch) < 32 for ch in text)
            or re.search(r"[\\/]|[A-Za-z]:|://|@|sha256:|[a-fA-F0-9]{32}", text)):
        return ""
    return text


def _fresh(value: Any, now_ms: int) -> bool:
    return type(value) is int and 0 <= now_ms - value <= MAX_SELF_CONTEXT_AGE_MS


def project_conversation_self_context(
    *, body: Mapping[str, Any] | None = None, host: Mapping[str, Any] | None = None,
    host_after: Mapping[str, Any] | None = None, registry: Mapping[str, Any] | None = None,
    library: Mapping[str, Any] | None = None, semantic: Mapping[str, Any] | None = None,
    input_descriptors: Mapping[str, Any] | None = None, recent_run: Any = None,
    now_ms: int,
) -> dict[str, Any]:
    """Null means UNKNOWN. Registration/implementation never grants availability."""
    body, host, after = _map(body), _map(host), _map(host_after)
    registry, library, semantic = _map(registry), _map(library), _map(semantic)
    body_known = body.get("schema") == BODY_PROPRIOCEPTION_SCHEMA and not body.get("read_error")
    body_current = body_known and body.get("coherent") is True and _fresh(body.get("projected_at_ms"), now_ms)
    rows = _map(body.get("capabilities")) if body_known else {}
    families: dict[str, Any] = {}
    for name, raw in list(rows.items())[:8]:
        if name not in {"window_target", "observation", "output_transport", "input", "device_health", "practice_permission"}:
            continue
        row = _map(raw)
        families[name] = {
            "implemented": _bool(row.get("capability_exists")),
            "registered": None,
            "configured": _bool(row.get("configured")) if body_current else None,
            "available": _bool(row.get("currently_valid")) if body_current else None,
            "verified": None, "currently_executable": False if body_current and row.get("currently_valid") is False else None,
            "source": _public_name(row.get("source")) or "ResidentBodyOwners",
            "generation_ref": _ref(row.get("generation")),
            "freshness": "FRESH" if body_current else "UNKNOWN",
        }
    observation = _map(rows.get("observation"))
    senses = _map(observation.get("facts"))
    families.setdefault("observation", {key: None for key in
        ("implemented", "registered", "configured", "available", "verified", "currently_executable")})
    families["observation"]["semantic_recognition_enabled"] = (
        _bool(senses.get("semantic_activation_enabled"))
        if body_current and observation.get("currently_valid") is True else None)
    # A fresh frame alone does not verify object recognition or gameplay ability.
    families["observation"]["arbitrary_visual_understanding_verified"] = None
    inputs = _map(rows.get("input"))
    input_facts = _map(inputs.get("facts"))
    device = _map(_map(rows.get("device_health")).get("facts"))
    descriptor_rows = _map(input_descriptors).get("backends")
    registered_input_families = None
    if isinstance(descriptor_rows, list):
        registered_input_families = sorted({
            str(family) for row in descriptor_rows[:32] if isinstance(row, Mapping) and row.get("dry_run") is False
            for family in row.get("capabilities", []) if family in {"mouse", "keyboard", "drag", "scroll", "text", "hotkey", "window_handle", "external_capability"}
        })

    entries = registry.get("entries")
    registration_current = (
        isinstance(entries, list) and not registry.get("read_error") and not library.get("read_error")
        and isinstance(library.get("entries"), list) and bool(library.get("state_hash"))
        and registry.get("source_library_revision") == library.get("revision")
        and registry.get("source_library_state_hash") == library.get("state_hash")
    )
    semantic_current = (registration_current and not semantic.get("read_error")
                        and semantic.get("source_registry_revision") == registry.get("registry_revision"))
    indexed = {entry.get("entry_key"): entry for entry in semantic.get("entries", [])
               if isinstance(entry, Mapping)} if semantic_current else {}
    skills = []
    for entry in (entries[:MAX_SKILL_NAMES] if registration_current else []):
        if not isinstance(entry, Mapping):
            continue
        item = _map(indexed.get(entry.get("entry_key")))
        aligned = bool(item) and all(item.get(key) == entry.get(key) for key in ("capability_id", "revision", "content_hash"))
        indexed_blocker = aligned and (item.get("planning_eligible") is False
            or item.get("semantic_relationship_eligible") is False or bool(item.get("dependency_blockers")))
        input_blocker = (body_current and entry.get("side_effect_policy") == "SEND_INPUT"
                         and inputs.get("currently_valid") is False)
        skills.append({
            "name": _public_name(entry.get("display_name")), "registered": True,
            "implemented": None, "configured": None,
            "available": False if indexed_blocker or input_blocker else None,
            "availability_basis": "indexed_requirements_blocked" if indexed_blocker else
                "current_input_guard_blocked" if input_blocker else "NOT_CHECKED",
            "verified": None, "currently_executable": False if indexed_blocker or input_blocker else None,
            "resource_verification": "NOT_RECHECKED_FOR_CHAT",
            "needs_fresh_applicability_and_admission": True,
        })
    learned = {
        "source": "LearnedCapabilityRegistry/LearnedBehaviorLibrary",
        "registered_count": len(entries) if registration_current else None,
        "samples": skills, "samples_truncated": len(entries) > MAX_SKILL_NAMES if registration_current else None,
        "registration_freshness": "FRESH" if registration_current else "UNKNOWN",
        "generation_ref": _ref([registry.get("registry_revision"), library.get("revision"), semantic.get("semantic_index_revision")]),
        "metadata_only": True, "all_registered_skills_currently_executable": None,
    }

    coherent = bool(host) and not host.get("read_error") and host == after
    state = host.get("state") if coherent else None
    active_id = host.get("active_run_id") if coherent else None
    active = (False if state == "IDLE" and active_id == "" else
              True if state in {"RUNNING", "STOPPING"} and isinstance(active_id, str) and active_id else None)
    last_id = host.get("last_terminal_run_id") if coherent else None
    recent = {"record_available": False if last_id == "" else None, "completed_successfully": None,
              "requested_operation_correlation": "UNKNOWN"}
    if last_id and recent_run is not None:
        def read(key: str) -> Any:
            return recent_run.get(key) if isinstance(recent_run, Mapping) else getattr(recent_run, key, None)
        if read("schema") == PRODUCT_RUN_VIEWMODEL_SCHEMA and read("run_id") == last_id:
            try:
                result = dict(read("result_summary") or {})
            except (ValueError, TypeError):
                result = {}
            result_matches = result.get("run_id") == last_id and bool(result.get("run_finished_at"))
            lifecycle = read("lifecycle_state")
            recent = {
                "record_available": True, "scope": "latest_formal_run_only",
                "requested_operation_correlation": "UNKNOWN",
                "finished_at": str(result.get("run_finished_at", ""))[:64] if result_matches else None,
                "result_ref": _ref([last_id, read("revision"), result]),
                "lifecycle": lifecycle if lifecycle in {"SUCCEEDED", "FAILED", "CANCELLED"} else "UNKNOWN",
                "completed_successfully": result.get("ok") if result_matches and type(result.get("ok")) is bool
                    and lifecycle in {"SUCCEEDED", "FAILED", "CANCELLED"}
                    and (lifecycle == "SUCCEEDED") == result.get("ok") else None,
            }
    authority = {
        "source": "CA1/CanonicalApplicationRunService/InputOwnership",
        "conversation_execution_authority": False, "model_is_advisory_only": True,
        "action_requires_human_confirmation": True, "confirmation_scope": "one_explicit_operation_only",
        "snapshot_is_not_permission": True, "new_action_admission": "NOT_PERFORMED_BY_CHAT",
        "input_occupied": _bool(inputs.get("occupied")) if body_current else None,
        "input_ownership_scope": "local_canonical_runs; human_and_other_process_state_unknown",
        "existing_run_input_authorized": _bool(inputs.get("authorized")) if body_current else None,
        "existing_run_grant_reusable_by_chat": False,
        "input_quarantined": _bool(input_facts.get("quarantined")) if body_current else None,
        "input_release_uncertain": _bool(input_facts.get("release_uncertain")) if body_current else None,
        "health_snapshot_fresh": _bool(device.get("fresh")) if body_current else None,
        "device_health_state": device.get("state") if body_current and device.get("fresh") is True
            and device.get("state") in HEALTH_STATES else "UNKNOWN",
        "fresh_health_admission_still_required": True,
    }
    return {
        "schema": CONVERSATION_SELF_CONTEXT_SCHEMA, "read_only": True, "observed_at_ms": now_ms,
        "capability": {"body_families": families, "registered_input_families": registered_input_families,
            "input_family_source": "InputBackendDescriptorRegistry; registration does not prove runtime binding",
            "learned_skills": learned, "general_gameplay_mastery_verified": None,
            "canonical_execution_path_implemented": True if coherent and state is not None else None},
        "authority": authority,
        "state": {"source": "ResidentApplicationHost/CanonicalApplicationRunService",
            "scope": "this_resident_canonical_execution_only",
            "freshness": "FRESH" if coherent else "UNKNOWN", "generation_ref": _ref(host) if coherent else "",
            "resident_task_active": active,
            "operating_computer": False if active is False and authority["input_occupied"] is False else None,
            "execution_confirmation_pending": None, "confirmation_state_source": "surface_local_not_observed",
            "conversation_mode": "ordinary_chat", "recent_result": recent},
        "execution_authority": False, "memory_write_authority": False,
    }


def unknown_conversation_self_context(*, now_ms: int) -> dict[str, Any]:
    return project_conversation_self_context(now_ms=now_ms)


def self_context_diagnostics(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Privacy-bounded status evidence only: no labels, paths, memory, grants or utterances."""
    capability, authority, state = (_map(snapshot.get(key)) for key in ("capability", "authority", "state"))
    families = _map(capability.get("body_families"))
    learned = _map(capability.get("learned_skills"))
    return {
        "snapshot_observed_at_ms": snapshot.get("observed_at_ms"),
        "body_axes": {name: {key: _bool(_map(families.get(name)).get(key)) for key in
            ("implemented", "registered", "configured", "available", "verified", "currently_executable")}
            for name in ("input", "observation")},
        "body_fresh": {name: _map(families.get(name)).get("freshness") == "FRESH" for name in ("input", "observation")},
        "input_family_count": len(capability["registered_input_families"]) if isinstance(capability.get("registered_input_families"), list) else None,
        "registered_skill_count": learned.get("registered_count") if type(learned.get("registered_count")) is int else None,
        "skill_sample_count": len(learned.get("samples", [])) if isinstance(learned.get("samples"), list) else 0,
        "skill_samples_truncated": _bool(learned.get("samples_truncated")),
        "registration_fresh": learned.get("registration_freshness") == "FRESH",
        "state_fresh": state.get("freshness") == "FRESH",
        "resident_task_active": _bool(state.get("resident_task_active")),
        "conversation_execution_authority": _bool(authority.get("conversation_execution_authority")),
        "action_requires_human_confirmation": _bool(authority.get("action_requires_human_confirmation")),
        "source_status": {key: "READ_OK" if _map(snapshot.get("_diagnostics")).get(key) is True else "UNKNOWN"
            for key in ("body", "host", "registry", "library", "semantic", "descriptors")},
    }
