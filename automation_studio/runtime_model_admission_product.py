from __future__ import annotations

"""RM1 explicit durable Runtime Model Admission product seam.

This module owns exactly one human-controlled durable state transition around an
already-saved, already-approved, already-bound, currently READY model binding:

    READY exact saved binding -> Admit for Runtime / Revoke Admission

The admission fact is deliberately stored beside (not inside) the Saved
Blueprint so the target Blueprint bytes remain the exact identity being admitted.
The fact is keyed by target Blueprint SHA-256 + ObserverProfile/observer slot +
ModelResource id/revision + artifact SHA-256.  A changed target, slot, revision,
or artifact identity therefore resolves to a different admission fact and cannot
reuse an old permission.

The RM1 writer remains a durable human-admission authority only: it never compiles
or runs a Blueprint, constructs a RuntimePlan, loads/infers a model, starts
Capture, sends input, or mutates approval, binding, ModelResource metadata, or
model artifacts.  From RM2 onward, the existing canonical approved-model product
host reads this fact and enforces it before runtime model materialization.
"""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Mapping
import uuid

from automation_studio.model_binding_readiness_product import (
    BLOCKED,
    READY,
    inspect_model_binding_readiness,
)

RUNTIME_MODEL_ADMISSION_FACT_SCHEMA = "runtime_model_admission_fact_v0_1"
RUNTIME_MODEL_ADMISSION_RECEIPT_SCHEMA = "runtime_model_admission_receipt_v0_1"
RUNTIME_MODEL_ADMISSION_CONTEXT_SCHEMA = "runtime_model_admission_context_v0_1"
RUNTIME_MODEL_ADMISSION_CONTRACT = (
    "explicit_human_ready_exact_saved_model_binding_runtime_admit_or_revoke_"
    "target_blueprint_sha256_observerprofile_observer_slot_modelresource_revision_artifact_sha256_identity_"
    "durable_atomic_fact_and_transition_receipt_idempotent_exact_admit_no_automatic_admission_"
    "no_approval_mutation_no_binding_mutation_no_artifact_mutation_no_runtimeplan_no_product_runner_"
    "no_model_load_no_model_inference_no_runtime_replace_no_capture_no_input_v0_1"
)

RUNTIME_MODEL_ADMISSION_ROOT_DIR = "runtime_model_admissions"
RUNTIME_MODEL_ADMISSION_FACTS_DIR = "facts"
RUNTIME_MODEL_ADMISSION_RECEIPTS_DIR = "receipts"

ADMISSION_NONE = "none"
ADMISSION_ADMITTED = "admitted"
ADMISSION_REVOKED = "revoked"


class RuntimeModelAdmissionError(ValueError):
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


def _read_json_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_UNREADABLE", f"{path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_INVALID", f"{path} must contain a JSON object")
    return deepcopy(dict(payload))


def _admission_root(target_blueprint: Path) -> Path:
    return target_blueprint.parent / RUNTIME_MODEL_ADMISSION_ROOT_DIR


def _identity_from_readiness_row(
    target_blueprint: Path,
    readiness: Mapping[str, Any],
    row: Mapping[str, Any],
) -> dict[str, str]:
    model = row.get("model_resource", {})
    artifact = row.get("artifact", {})
    if not isinstance(model, Mapping) or not isinstance(artifact, Mapping):
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_BINDING_IDENTITY_INVALID", "readiness row lacks model/artifact identity")
    identity = {
        "target_blueprint_name": target_blueprint.name,
        "target_blueprint_sha256": str(readiness.get("target_blueprint_sha256", "") or ""),
        "observer_profile_id": str(row.get("observer_profile_id", "") or ""),
        "observer_id": str(row.get("observer_id", "") or ""),
        "model_resource_id": str(model.get("model_resource_id", "") or ""),
        "resource_revision": str(model.get("resource_revision", "") or ""),
        "artifact_sha256": str(artifact.get("expected_sha256", "") or "").lower(),
    }
    missing = [key for key, value in identity.items() if not value]
    if missing:
        raise RuntimeModelAdmissionError(
            "RUNTIME_MODEL_ADMISSION_BINDING_IDENTITY_INVALID",
            "missing=" + ",".join(missing),
        )
    return identity


def runtime_model_admission_id(identity: Mapping[str, Any]) -> str:
    normalized = {
        "target_blueprint_name": str(identity.get("target_blueprint_name", "") or ""),
        "target_blueprint_sha256": str(identity.get("target_blueprint_sha256", "") or ""),
        "observer_profile_id": str(identity.get("observer_profile_id", "") or ""),
        "observer_id": str(identity.get("observer_id", "") or ""),
        "model_resource_id": str(identity.get("model_resource_id", "") or ""),
        "resource_revision": str(identity.get("resource_revision", "") or ""),
        "artifact_sha256": str(identity.get("artifact_sha256", "") or "").lower(),
    }
    if any(not value for value in normalized.values()):
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_BINDING_IDENTITY_INVALID", repr(normalized))
    return "runtime_model_admission." + _sha256_json(normalized)[:40]


def _fact_path(target_blueprint: Path, admission_id: str) -> Path:
    return _admission_root(target_blueprint) / RUNTIME_MODEL_ADMISSION_FACTS_DIR / f"{admission_id}.json"


def _receipt_path(target_blueprint: Path, transition_id: str) -> Path:
    return _admission_root(target_blueprint) / RUNTIME_MODEL_ADMISSION_RECEIPTS_DIR / f"{transition_id}.json"


def _validate_fact_identity(fact: Mapping[str, Any], *, admission_id: str, identity: Mapping[str, Any]) -> None:
    if not fact:
        return
    if str(fact.get("schema", "") or "") != RUNTIME_MODEL_ADMISSION_FACT_SCHEMA:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_SCHEMA_INVALID", str(fact.get("schema", "") or ""))
    if str(fact.get("admission_id", "") or "") != admission_id:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_IDENTITY_MISMATCH", "admission_id mismatch")
    durable_identity = fact.get("identity", {})
    if not isinstance(durable_identity, Mapping) or dict(durable_identity) != dict(identity):
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_IDENTITY_MISMATCH", "exact identity mismatch")
    state = str(fact.get("state", "") or "")
    if state not in {ADMISSION_ADMITTED, ADMISSION_REVOKED}:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_STATE_INVALID", state)
    try:
        revision = int(fact.get("admission_revision", 0) or 0)
    except Exception as exc:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_REVISION_INVALID", repr(fact.get("admission_revision"))) from exc
    if revision <= 0:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_FACT_REVISION_INVALID", str(revision))


def _project_row(
    target: Path,
    readiness: Mapping[str, Any],
    row: Mapping[str, Any],
) -> dict[str, Any]:
    identity = _identity_from_readiness_row(target, readiness, row)
    admission_id = runtime_model_admission_id(identity)
    fact_path = _fact_path(target, admission_id)
    fact = _read_json_mapping(fact_path)
    _validate_fact_identity(fact, admission_id=admission_id, identity=identity)
    state = str(fact.get("state", ADMISSION_NONE) or ADMISSION_NONE) if fact else ADMISSION_NONE
    revision = int(fact.get("admission_revision", 0) or 0) if fact else 0
    return {
        "observer_profile_id": identity["observer_profile_id"],
        "observer_id": identity["observer_id"],
        "observer_type": str(row.get("observer_type", "") or ""),
        "binding_status": str(row.get("status", "") or ""),
        "binding_issue_codes": list(row.get("issue_codes", []) or []),
        "model_resource_id": identity["model_resource_id"],
        "approval_status": str((row.get("model_resource") or {}).get("approval_status", "") or ""),
        "model_resource_name": str((row.get("model_resource") or {}).get("resource_name", "") or ""),
        "resource_revision": identity["resource_revision"],
        "artifact_sha256": identity["artifact_sha256"],
        "artifact_path": str((row.get("artifact") or {}).get("relative_path", "") or ""),
        "training_job_id": str((row.get("artifact") or {}).get("training_job_id", "") or ""),
        "target_blueprint_sha256": identity["target_blueprint_sha256"],
        "identity": identity,
        "admission_id": admission_id,
        "admission_state": state,
        "admission_revision": revision,
        "fact_path": str(fact_path.resolve(strict=False)),
        "fact": fact,
        "can_admit": str(row.get("status", "") or "") == READY and state != ADMISSION_ADMITTED,
        "can_revoke": state == ADMISSION_ADMITTED,
        "exact_admission_present": bool(fact),
    }


def _historical_facts(target: Path, current_ids: set[str]) -> list[dict[str, Any]]:
    facts_dir = _admission_root(target) / RUNTIME_MODEL_ADMISSION_FACTS_DIR
    if not facts_dir.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(facts_dir.glob("runtime_model_admission.*.json")):
        fact = _read_json_mapping(path)
        admission_id = str(fact.get("admission_id", "") or "")
        identity = fact.get("identity", {})
        if not isinstance(identity, Mapping):
            continue
        if str(identity.get("target_blueprint_name", "") or "") != target.name:
            continue
        try:
            _validate_fact_identity(fact, admission_id=admission_id, identity=identity)
        except RuntimeModelAdmissionError:
            raise
        rows.append(
            {
                "admission_id": admission_id,
                "state": str(fact.get("state", "") or ""),
                "admission_revision": int(fact.get("admission_revision", 0) or 0),
                "identity": deepcopy(dict(identity)),
                "fact_path": str(path.resolve(strict=False)),
                "matches_current_exact_binding": admission_id in current_ids,
            }
        )
    return rows


def inspect_runtime_model_admission_context(target_blueprint_path: str | Path) -> dict[str, Any]:
    """Freshly project binding readiness and durable exact admission state.

    This function is read-only.  It deliberately delegates all binding/artifact
    validity to the already-sealed TW6 readiness service and only overlays RM1's
    separate durable admission facts.
    """

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not target.is_file():
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_TARGET_BLUEPRINT_NOT_FOUND", str(target))
    readiness = inspect_model_binding_readiness(target)
    rows = [_project_row(target, readiness, row) for row in list(readiness.get("bindings", []) or [])]
    current_ids = {str(row["admission_id"]) for row in rows}
    historical = _historical_facts(target, current_ids)
    return {
        "schema": RUNTIME_MODEL_ADMISSION_CONTEXT_SCHEMA,
        "contract": RUNTIME_MODEL_ADMISSION_CONTRACT,
        "target_blueprint_path": str(target),
        "target_blueprint_sha256": str(readiness.get("target_blueprint_sha256", "") or ""),
        "fresh_saved_blueprint_reload": True,
        "readiness_overall_status": str(readiness.get("overall_status", "") or ""),
        "readiness_issue_codes": list(readiness.get("issue_codes", []) or []),
        "binding_count": len(rows),
        "bindings": rows,
        "historical_admissions": historical,
        "admitted_binding_count": sum(row["admission_state"] == ADMISSION_ADMITTED for row in rows),
        "revoked_binding_count": sum(row["admission_state"] == ADMISSION_REVOKED for row in rows),
        "ready_unadmitted_binding_count": sum(row["binding_status"] == READY and row["admission_state"] != ADMISSION_ADMITTED for row in rows),
        "runtime_enforcement_active": False,
        "automatic_admission": False,
        "runtime_run_started": False,
        "model_loaded": False,
        "model_inference": False,
        "runtime_model_replaced": False,
        "capture_started": False,
        "input_sent": False,
    }


def _find_current_row(context: Mapping[str, Any], observer_profile_id: str, observer_id: str) -> dict[str, Any]:
    matches = [
        deepcopy(dict(row))
        for row in list(context.get("bindings", []) or [])
        if str(row.get("observer_profile_id", "") or "") == str(observer_profile_id)
        and str(row.get("observer_id", "") or "") == str(observer_id)
    ]
    if len(matches) != 1:
        raise RuntimeModelAdmissionError(
            "RUNTIME_MODEL_ADMISSION_EXACT_BOUND_SLOT_REQUIRED",
            f"observer_profile_id={observer_profile_id!r}; observer_id={observer_id!r}; matched={len(matches)}",
        )
    return matches[0]


def _validate_expected_row(
    context: Mapping[str, Any],
    row: Mapping[str, Any],
    *,
    expected_target_blueprint_sha256: str,
    expected_model_resource_id: str,
    expected_resource_revision: str,
    expected_artifact_sha256: str,
) -> None:
    checks = {
        "target_blueprint_sha256": str(context.get("target_blueprint_sha256", "") or ""),
        "model_resource_id": str(row.get("model_resource_id", "") or ""),
        "resource_revision": str(row.get("resource_revision", "") or ""),
        "artifact_sha256": str(row.get("artifact_sha256", "") or "").lower(),
    }
    expected = {
        "target_blueprint_sha256": str(expected_target_blueprint_sha256 or ""),
        "model_resource_id": str(expected_model_resource_id or ""),
        "resource_revision": str(expected_resource_revision or ""),
        "artifact_sha256": str(expected_artifact_sha256 or "").lower(),
    }
    for key, actual in checks.items():
        wanted = expected[key]
        if not wanted or wanted != actual:
            raise RuntimeModelAdmissionError(
                "RUNTIME_MODEL_ADMISSION_STALE_IDENTITY",
                f"{key}: expected={wanted!r}; actual={actual!r}",
            )


def _transition_id(admission_id: str, revision: int, action: str) -> str:
    return "runtime_model_admission_transition." + _sha256_json(
        {"admission_id": admission_id, "admission_revision": int(revision), "action": str(action)}
    )[:40]


def submit_runtime_model_admission(
    target_blueprint_path: str | Path,
    *,
    action: str,
    observer_profile_id: str,
    observer_id: str,
    expected_target_blueprint_sha256: str,
    expected_model_resource_id: str,
    expected_resource_revision: str,
    expected_artifact_sha256: str,
    expected_admission_revision: int = 0,
    reason: str = "",
) -> dict[str, Any]:
    """Commit one explicit human Admit/Revoke transition for an exact slot."""

    normalized = str(action or "").strip().lower()
    if normalized not in {"admit", "revoke"}:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_ACTION_INVALID", normalized)

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    context = inspect_runtime_model_admission_context(target)
    row = _find_current_row(context, observer_profile_id, observer_id)
    _validate_expected_row(
        context,
        row,
        expected_target_blueprint_sha256=expected_target_blueprint_sha256,
        expected_model_resource_id=expected_model_resource_id,
        expected_resource_revision=expected_resource_revision,
        expected_artifact_sha256=expected_artifact_sha256,
    )

    identity = deepcopy(dict(row["identity"]))
    admission_id = str(row["admission_id"])
    fact_path = _fact_path(target, admission_id)
    current = _read_json_mapping(fact_path)
    _validate_fact_identity(current, admission_id=admission_id, identity=identity)
    current_state = str(current.get("state", ADMISSION_NONE) or ADMISSION_NONE) if current else ADMISSION_NONE
    current_revision = int(current.get("admission_revision", 0) or 0) if current else 0

    expected_revision = int(expected_admission_revision or 0)
    if expected_revision and expected_revision != current_revision:
        raise RuntimeModelAdmissionError(
            "RUNTIME_MODEL_ADMISSION_STALE_FACT_REVISION",
            f"expected={expected_revision}; actual={current_revision}",
        )

    desired_state = ADMISSION_ADMITTED if normalized == "admit" else ADMISSION_REVOKED
    if current_state == desired_state:
        result = deepcopy(current)
        result.update(
            {
                "fact_path": str(fact_path.resolve(strict=False)),
                "idempotent_replay": True,
                "transition_applied": False,
                "runtime_enforcement_active": False,
            }
        )
        return result

    if normalized == "admit" and str(row.get("binding_status", "") or "") != READY:
        raise RuntimeModelAdmissionError(
            "RUNTIME_MODEL_ADMISSION_BINDING_NOT_READY",
            ",".join(str(code) for code in list(row.get("binding_issue_codes", []) or [])) or BLOCKED,
        )
    if normalized == "revoke" and current_state == ADMISSION_NONE:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_NOT_FOUND", admission_id)

    next_revision = current_revision + 1
    transition_id = _transition_id(admission_id, next_revision, normalized)
    receipt_path = _receipt_path(target, transition_id)
    now = time.time()
    receipt = {
        "schema": RUNTIME_MODEL_ADMISSION_RECEIPT_SCHEMA,
        "contract": RUNTIME_MODEL_ADMISSION_CONTRACT,
        "transition_id": transition_id,
        "state": "prepared",
        "action": normalized,
        "operator_kind": "human",
        "reason": str(reason or "").strip(),
        "prepared_at_unix": now,
        "target_blueprint_path": str(target),
        "admission_id": admission_id,
        "admission_revision": next_revision,
        "before_state": current_state,
        "after_state": desired_state,
        "identity": identity,
        "readiness_status_at_transition": str(row.get("binding_status", "") or ""),
        "runtime_enforcement_active": False,
        "automatic_admission": False,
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
    _atomic_write_json(receipt_path, receipt)

    fact = {
        "schema": RUNTIME_MODEL_ADMISSION_FACT_SCHEMA,
        "contract": RUNTIME_MODEL_ADMISSION_CONTRACT,
        "admission_id": admission_id,
        "state": desired_state,
        "admission_revision": next_revision,
        "identity": identity,
        "operator_kind": "human",
        "reason": str(reason or "").strip(),
        "state_changed_at_unix": now,
        "admitted_at_unix": now if desired_state == ADMISSION_ADMITTED else float(current.get("admitted_at_unix", 0) or 0),
        "revoked_at_unix": now if desired_state == ADMISSION_REVOKED else 0.0,
        "admission_count": int(current.get("admission_count", 0) or 0) + (1 if desired_state == ADMISSION_ADMITTED else 0),
        "revoke_count": int(current.get("revoke_count", 0) or 0) + (1 if desired_state == ADMISSION_REVOKED else 0),
        "last_transition_id": transition_id,
        "last_receipt_path": str(receipt_path.resolve(strict=False)),
        "runtime_enforcement_active": False,
        "automatic_admission": False,
    }
    _atomic_write_json(fact_path, fact)

    verified = _read_json_mapping(fact_path)
    _validate_fact_identity(verified, admission_id=admission_id, identity=identity)
    if str(verified.get("state", "") or "") != desired_state or int(verified.get("admission_revision", 0) or 0) != next_revision:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_POST_COMMIT_MISMATCH", admission_id)

    receipt.update(
        {
            "state": "committed",
            "committed_at_unix": time.time(),
            "fact_path": str(fact_path.resolve(strict=False)),
            "fact_sha256": _sha256_file(fact_path),
        }
    )
    _atomic_write_json(receipt_path, receipt)

    result = deepcopy(verified)
    result.update(
        {
            "fact_path": str(fact_path.resolve(strict=False)),
            "receipt_path": str(receipt_path.resolve(strict=False)),
            "transition_id": transition_id,
            "transition_applied": True,
            "idempotent_replay": False,
            "runtime_enforcement_active": False,
        }
    )
    return result


def resolve_runtime_model_admission_fact(
    target_blueprint_path: str | Path,
    *,
    target_blueprint_sha256: str,
    observer_profile_id: str,
    observer_id: str,
    model_resource_id: str,
    resource_revision: str,
    artifact_sha256: str,
    require_admitted: bool = True,
) -> dict[str, Any]:
    """Read the deterministic exact admission fact for canonical enforcement.

    This resolver is read-only.  RM2's existing approved-model product-host seam
    consumes it before model materialization instead of inventing a second store;
    the admission writer gains no RuntimePlan, Runner, model-load, inference,
    Capture, or input authority.
    """

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    identity = {
        "target_blueprint_name": target.name,
        "target_blueprint_sha256": str(target_blueprint_sha256 or ""),
        "observer_profile_id": str(observer_profile_id or ""),
        "observer_id": str(observer_id or ""),
        "model_resource_id": str(model_resource_id or ""),
        "resource_revision": str(resource_revision or ""),
        "artifact_sha256": str(artifact_sha256 or "").lower(),
    }
    admission_id = runtime_model_admission_id(identity)
    fact_path = _fact_path(target, admission_id)
    fact = _read_json_mapping(fact_path)
    if not fact:
        raise RuntimeModelAdmissionError("RUNTIME_MODEL_ADMISSION_NOT_FOUND", admission_id)
    _validate_fact_identity(fact, admission_id=admission_id, identity=identity)
    if require_admitted and str(fact.get("state", "") or "") != ADMISSION_ADMITTED:
        raise RuntimeModelAdmissionError(
            "RUNTIME_MODEL_ADMISSION_NOT_ADMITTED",
            f"admission_id={admission_id}; state={fact.get('state')!r}",
        )
    result = deepcopy(fact)
    result["fact_path"] = str(fact_path.resolve(strict=False))
    return result


def runtime_model_admission_authority_facts() -> dict[str, bool]:
    return {
        "explicit_human_runtime_model_admission_authority": True,
        "explicit_human_runtime_model_revoke_authority": True,
        "ready_binding_required_for_admit": True,
        "exact_target_blueprint_identity_required": True,
        "exact_observer_slot_identity_required": True,
        "exact_model_resource_revision_required": True,
        "exact_artifact_sha256_required": True,
        "durable_admission_fact": True,
        "durable_transition_receipt": True,
        "idempotent_exact_admit": True,
        "automatic_admission_authority": False,
        "approval_mutation_authority": False,
        "binding_mutation_authority": False,
        "artifact_mutation_authority": False,
        "runtime_enforcement_authority": False,
        "runtime_plan_authority": False,
        "product_runner_authority": False,
        "runtime_model_replacement_authority": False,
        "model_loading_authority": False,
        "model_inference_authority": False,
        "capture_session_authority": False,
        "input_authority": False,
    }


__all__ = [
    "RUNTIME_MODEL_ADMISSION_FACT_SCHEMA",
    "RUNTIME_MODEL_ADMISSION_RECEIPT_SCHEMA",
    "RUNTIME_MODEL_ADMISSION_CONTEXT_SCHEMA",
    "RUNTIME_MODEL_ADMISSION_CONTRACT",
    "RUNTIME_MODEL_ADMISSION_ROOT_DIR",
    "ADMISSION_NONE",
    "ADMISSION_ADMITTED",
    "ADMISSION_REVOKED",
    "RuntimeModelAdmissionError",
    "runtime_model_admission_id",
    "inspect_runtime_model_admission_context",
    "submit_runtime_model_admission",
    "resolve_runtime_model_admission_fact",
    "runtime_model_admission_authority_facts",
]
