"""Stateless presentation of formal owners, never an admission or Body store."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.intent_arbiter import scene_identity_from_scene_state
from automation_studio.scene_state_source import project_scene_state_age_validity


BODY_PROPRIOCEPTION_SCHEMA = "body_proprioception_snapshot_v0_1"


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _source_identity(value: Mapping[str, Any]) -> dict[str, Any]:
    # Content identity is presentation metadata; file locations are not Brain authority.
    return {key: value.get(key) for key in (
        "schema", "sha256", "byte_size", "observation_layer_stack_sha256"
    )} | {"layer_count": len(value.get("observation_layers") or [])}


def _entry(source: str, *, exists: bool | None, configured: bool | None,
           valid: bool | None, authorized: bool | None = None,
           occupied: bool | None = None, reason: str = "",
           facts: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {
        "source": source, "capability_exists": exists, "configured": configured,
        "currently_valid": valid, "authorized": authorized, "occupied": occupied,
        "unavailable_reason": reason, "facts": deepcopy(dict(facts or {})),
    }


def project_body_proprioception(
    *, host: Mapping[str, Any], target: Mapping[str, Any],
    environment: Mapping[str, Any], input_state: Mapping[str, Any],
    permission: Mapping[str, Any], device: Mapping[str, Any],
    now_ms: int, monotonic_ms: float, coherent: bool = True,
) -> dict[str, Any]:
    """Project cached facts; wall and monotonic timestamps retain their own basis.

    A cached lease is not OS-liveness proof; a standing policy is not runtime
    authorization.  Unknown fields stay null instead of fabricating availability.
    """
    host, target, env = _mapping(host), _mapping(target), _mapping(environment)
    inputs, permission, device = _mapping(input_state), _mapping(permission), _mapping(device)
    scene = _mapping(env.get("last_observation"))
    lineage = _mapping(env.get("last_observation_lineage"))
    lease = _mapping(target.get("runtime_lease"))
    configured_identity = _mapping(env.get("configured_source_identity"))
    observed_identity = _mapping(env.get("last_observation_source_identity"))
    age = project_scene_state_age_validity(scene, now_ms=monotonic_ms).to_dict()
    context_matches = bool(lineage) and (
        lineage.get("observation_context_generation") == env.get("observation_generation")
    )
    source_keys = ("schema", "source_blueprint_path", "sha256", "byte_size",
                   "observation_layer_stack_sha256", "observation_layers")
    source_matches = bool(configured_identity and observed_identity) and all(
        configured_identity.get(key) == observed_identity.get(key) for key in source_keys
    )
    target_matches = lineage.get("product_window_target_authority_consumed") is True and bool(lease) and all(
        lineage.get(key) == value for key, value in (
            ("product_window_target_profile_id", target.get("active_profile_id")),
            ("product_binding_generation", target.get("binding_generation")),
            ("product_window_generation", target.get("window_generation")),
            ("product_window_target_lease_id", lease.get("lease_id")),
        )
    )
    observation_reason = ""
    if env.get("read_error") or not env:
        observation_reason = str(env.get("read_error") or "OBSERVATION_OWNER_UNAVAILABLE")
    elif env.get("closed") or env.get("effective_mode") == "DISABLED":
        observation_reason = "OBSERVATION_DISABLED"
    elif env.get("last_error"):
        observation_reason = str(env["last_error"])
    elif not context_matches or not source_matches:
        observation_reason = "OBSERVATION_SOURCE_OR_GENERATION_UNPROVEN"
    elif lineage.get("product_window_target_authority_consumed") and not target_matches:
        observation_reason = "WINDOW_TARGET_GENERATION_MISMATCH"
    elif not age["is_current"]:
        observation_reason = age["reason"]
    perception = _mapping(scene.get("perception"))
    activation = _mapping(perception.get("observer_activation") or scene.get("observer_activation"))
    valid_observation = bool(env and scene and coherent and not observation_reason)
    observation_mode = scene.get("observation_mode") or perception.get("observation_mode")
    semantic_reason = ("SEMANTIC_OBSERVERS_INACTIVE" if activation.get("enabled") is False or
                       observation_mode == "frame_probe_only" else "")
    target_reason = str(target.get("read_error") or target.get("reason") or "")
    bound = target.get("status") == "BOUND_RESOLVED" and bool(lease)
    target_valid = True if bound and target_matches and valid_observation else (None if bound else False)
    if bound and target_valid is None:
        target_reason = "CACHED_LEASE_REQUIRES_RUNTIME_REVALIDATION"
    actuation = _mapping(inputs.get("actuation"))
    bindings = list(actuation.get("bindings") or [])[:16]
    actuation_configured = bool(bindings) if actuation else None
    safety_cleanup = _mapping(inputs.get("cleanup_receipt"))
    active_run_ids = list(inputs.get("active_run_ids") or [])
    profiles = list(permission.get("profiles") or [])[:32]
    grants = list(actuation.get("authorizations") or [])[:8]
    authorized = False if not active_run_ids or inputs.get("quarantined") else None
    if grants and active_run_ids and not inputs.get("quarantined"):
        times = [(item.get("issued_at_ms"), item.get("expires_at_ms")) for item in grants]
        if all(type(start) is int and type(end) is int for start, end in times):
            authorized = all(start <= now_ms <= end for start, end in times)
        if any(item.get("runtime_closed") is True for item in grants) or actuation.get("release_uncertain"):
            authorized = False
    if actuation.get("release_uncertain"):
        authorized = False
    interactive_available = host.get("interactive_available")
    continuity_available = interactive_available is not False
    input_blocked = bool(
        inputs.get("quarantined")
        or actuation.get("release_uncertain")
        or not continuity_available
    )
    input_reason = str(inputs.get("read_error") or inputs.get("reason") or
                       ("INPUT_RELEASE_UNCONFIRMED" if actuation.get("release_uncertain") else
                        "RUNTIME_AUTHORIZATION_EXPIRED_OR_CLOSED" if grants and authorized is False else
                        "SYSTEM_CONTINUITY_UNAVAILABLE" if not continuity_available else
                        "RUNTIME_FINAL_ADMISSION_REQUIRED"))
    rows = {
        "window_target": _entry(
            "ProductWindowTargetAuthority", exists=True if target else None,
            configured=bool(target.get("active_profile_id")) if target else None,
            valid=target_valid if target else None,
            reason=target_reason or ("" if target_valid else "WINDOW_TARGET_UNBOUND"),
            facts={key: target.get(key) for key in (
                "status", "active_profile_id", "binding_generation", "window_generation", "profile_store_revision"
            )} | {"lease_id": lease.get("lease_id"), "resolved_at_ms": lease.get("resolved_at_ms"),
                 "validity_basis": "fresh_observation_same_lease" if target_valid else "cached_authority_only",
                 "foreground_fallback": False},
        ),
        "observation": _entry(
            "ResidentEnvironmentContext/SceneState", exists=True if env and not env.get("read_error") else None,
            configured=bool(env.get("source_blueprint_path")) if env else None,
            valid=valid_observation if env and not env.get("read_error") else None,
            occupied=env.get("active_task"), reason=observation_reason or semantic_reason,
            facts={"configured_mode": env.get("configured_mode"), "effective_mode": env.get("effective_mode"),
                   "worker_alive": env.get("observation_thread_alive"), "generation": env.get("observation_generation"),
                   "session_id": env.get("active_observation_session_id"), "source_identity": _source_identity(configured_identity),
                   "observed_source_identity": _source_identity(observed_identity), "scene_identity": scene_identity_from_scene_state(scene),
                   "freshness": age, "last_invalidation_reason": env.get("last_invalidation_reason"),
                   "observation_mode": observation_mode,
                   "semantic_activation_enabled": activation.get("enabled"),
                   "active_observer_ids": list(activation.get("active_observer_ids") or [])[:32],
                   "active_model_resource_ids": list(activation.get("active_model_resource_ids") or [])[:32]},
        ),
        "output_transport": _entry(
            "DesktopActuationProductRuntime/OutputTransport", exists=True,
            configured=actuation_configured, valid=False if input_blocked else None,
            authorized=authorized,
            occupied=bool(active_run_ids), reason=input_reason if bindings else
                str(inputs.get("read_error") or "NO_ACTIVE_RUN_TRANSPORT"),
            facts={"scope": "current_canonical_run_not_ui_draft", "run_id": inputs.get("run_id"),
                   "execution_mode": inputs.get("execution_mode"), "bindings": bindings},
        ),
        "input": _entry(
            "InputOwnership/CanonicalApplicationRunService", exists=True if inputs else None,
            configured=actuation_configured, valid=False if input_blocked else None,
            authorized=authorized,
            occupied=bool(active_run_ids) if inputs and not inputs.get("read_error") else None,
            reason=input_reason,
            facts={"run_id": inputs.get("run_id"), "ownership": list(actuation.get("ownership") or [])[:32],
                   "logical_clean": actuation.get("logical_clean"), "quarantined": inputs.get("quarantined"),
                   "release_uncertain": actuation.get("release_uncertain"),
                   "terminal_input_release_confirmed": safety_cleanup.get("terminal_input_release_confirmed"),
                   "cleanup_run_id": safety_cleanup.get("run_id"),
                   "occupation_scope": "local_canonical_run; other_process_and_human_unknown"},
        ),
        "practice_permission": _entry(
            "PracticePermissionService", exists=True if permission and not permission.get("read_error") else None,
            configured=bool(profiles) if permission else None, valid=None, authorized=False,
            reason=str(permission.get("read_error") or "STANDING_POLICY_NOT_RUNTIME_AUTHORIZATION"),
            facts={"state_revision": permission.get("state_revision"), "profiles": profiles,
                   "truncated": permission.get("profile_count", len(profiles)) > len(profiles),
                   "scope": "standing_policy; exact_task_budget_target_require_fresh_admission"},
        ),
        "device_health": _entry(
            "DeviceHealthBodyService", exists=True if device and not device.get("read_error") else None,
            configured=True if device and not device.get("read_error") else None,
            valid=device.get("fresh") if isinstance(device.get("fresh"), bool) else None,
            reason=str(device.get("read_error") or ";".join(device.get("reason_codes") or [])),
            facts={key: device.get(key) for key in (
                "state", "health_generation", "sampled_at_ms", "age_ms", "fresh",
                "risk_coverage", "cooldown", "components"
            )} | {"clock_basis": "unix_ms", "admission_authority": False},
        ),
    }
    rows["output_transport"]["facts"]["run_authorizations"] = list(actuation.get("authorizations") or [])[:8]
    if not continuity_available:
        for key in ("window_target", "observation", "output_transport", "input"):
            rows[key]["currently_valid"] = False
            rows[key]["unavailable_reason"] = "SYSTEM_CONTINUITY_UNAVAILABLE"
        rows["output_transport"]["authorized"] = False
        rows["input"]["authorized"] = False
    # Every row identifies observation time, not just the time the UI was opened.
    for key, row in rows.items():
        row["freshness"] = {"status": "READ_AT_SOURCE", "read_at_ms": now_ms,
                            "clock_basis": "unix_ms", "not_execution_liveness_proof": True}
        row["generation"] = {
            "host_epoch": host.get("host_epoch"),
            "continuity": host.get("continuity_generation"),
        }
        raw = {"window_target": target, "observation": env, "output_transport": inputs,
               "input": inputs, "practice_permission": permission, "device_health": device}[key]
        if raw.get("read_error"):
            for field in ("capability_exists", "configured", "currently_valid", "authorized", "occupied"):
                row[field] = None
            row["unavailable_reason"] = str(raw["read_error"])
    rows["observation"]["freshness"] = age
    rows["observation"]["generation"].update({"context": env.get("observation_generation"),
                                              "scene": scene_identity_from_scene_state(scene)})
    rows["window_target"]["generation"].update({"binding": target.get("binding_generation"),
                                                "window": target.get("window_generation")})
    rows["window_target"]["freshness"] = {"resolved_at_ms": lease.get("resolved_at_ms"),
                                            "clock_basis": "unix_ms", "current_os_liveness_checked": False}
    rows["input"]["generation"]["run_id"] = inputs.get("run_id")
    rows["output_transport"]["generation"]["run_id"] = inputs.get("run_id")
    rows["practice_permission"]["generation"]["revision"] = permission.get("state_revision")
    rows["device_health"]["generation"]["health"] = device.get("health_generation")
    rows["device_health"]["freshness"] = {key: device.get(key) for key in ("fresh", "sampled_at_ms", "age_ms")}
    rows["device_health"]["freshness"]["clock_basis"] = "unix_ms"
    if not coherent:
        for row in rows.values():
            row["currently_valid"] = None
            row["authorized"] = None
            row["unavailable_reason"] = row["unavailable_reason"] or "BODY_SOURCE_CHANGED_DURING_READ"
    return {
        "schema": BODY_PROPRIOCEPTION_SCHEMA, "read_only": True,
        "projection_only": True, "execution_authority": False, "admission_authority": False,
        "projected_at_ms": now_ms, "monotonic_at_ms": monotonic_ms,
        "coherent": coherent, "host_epoch": host.get("host_epoch"), "host_state": host.get("state"),
        "continuity_generation": host.get("continuity_generation"),
        "runtime_continuity_available": interactive_available,
        "last_continuity_break_reason": host.get("last_continuity_break_reason"),
        "last_continuity_break_at_ms": host.get("last_continuity_break_at_ms"),
        "snapshot_is_not_execution_permission": True, "capabilities": rows,
    }
