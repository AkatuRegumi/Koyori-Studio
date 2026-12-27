from __future__ import annotations

"""VD3 guided runtime-model admission for Vision Model Deployment.

The normal wizard may collapse expert slot selection into one explicit human
confirmation for the exact set of observer slots authored by VD1 and bound by
VD2, but the durable transition authority remains the existing RM1/TW7 product
submit_runtime_model_admission.

This module performs only read-only plan projection plus delegation to that
sealed per-slot writer. It never edits the Blueprint, approves/binds models,
loads or infers a model, starts capture, sends input, constructs RuntimePlan, or
runs the product.
"""

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.model_binding_readiness_product import READY
from automation_studio.runtime_model_admission_product import (
    ADMISSION_ADMITTED,
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)
from automation_studio.vision_model_deployment_product import deployment_model_rows,inspect_vision_deployment_identity


VISION_MODEL_ADMISSION_PLAN_SCHEMA = "vision_model_admission_plan_v0_1"
VISION_MODEL_ADMISSION_RESULT_SCHEMA = "vision_model_admission_result_v0_1"
VISION_MODEL_ADMISSION_CONTRACT = (
    "vd1_exact_observer_set_tw6_ready_explicit_human_confirmed_existing_rm1_per_slot_"
    "durable_admission_no_blueprint_mutation_no_model_load_no_capture_no_input_no_runner_v0_1"
)


class VisionModelAdmissionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _deployment_identity(target: Path) -> dict[str, Any]:
    try:raw = inspect_vision_deployment_identity(target)
    except Exception as exc:
        raise VisionModelAdmissionError("VISION_ADMIT_TARGET_CONFIGURATION_INVALID",f"{type(exc).__name__}:{exc}") from exc
    if not isinstance(raw, Mapping) or not raw:
        raise VisionModelAdmissionError("VISION_ADMIT_VD1_TARGET_REQUIRED", str(target))
    identity = deepcopy(dict(raw))
    models = deployment_model_rows(identity) if identity.get("models") else []
    required = ((
        "model_resource_id",
        "resource_revision",
        "artifact_sha256",
    ) if not models else ()) + (
        "observer_profile_id",
        "observer_ids",
    )
    missing = [key for key in required if identity.get(key) in (None, "", [])]
    if missing:
        raise VisionModelAdmissionError(
            "VISION_ADMIT_VD1_METADATA_INCOMPLETE",
            ",".join(missing),
        )
    raw_ids = identity.get("observer_ids")
    if not isinstance(raw_ids, list):
        raise VisionModelAdmissionError(
            "VISION_ADMIT_OBSERVER_IDS_INVALID",
            type(raw_ids).__name__,
        )
    observer_ids = [str(item or "").strip() for item in raw_ids]
    if any(not item for item in observer_ids) or len(set(observer_ids)) != len(observer_ids):
        raise VisionModelAdmissionError(
            "VISION_ADMIT_OBSERVER_IDS_INVALID",
            repr(raw_ids),
        )
    identity["observer_ids"] = observer_ids
    return identity


def _validate_exact_rows(
    context: Mapping[str, Any],
    deployment: Mapping[str, Any],
) -> list[dict[str, Any]]:
    profile_id = str(deployment["observer_profile_id"])
    expected_ids = set(str(item) for item in list(deployment["observer_ids"]))
    models = deployment_model_rows(deployment)
    by_observer = {oid:m for m in models for oid in m["observer_ids"]}

    all_rows = [deepcopy(dict(item)) for item in list(context.get("bindings", []) or [])]
    rows = [
        row
        for row in all_rows
        if str(row.get("observer_profile_id", "") or "") == profile_id
        and str(row.get("observer_id", "") or "") in expected_ids
    ]
    actual_ids = {str(row.get("observer_id", "") or "") for row in rows}
    if actual_ids != expected_ids or len(rows) != len(expected_ids):
        raise VisionModelAdmissionError(
            "VISION_ADMIT_EXACT_OBSERVER_SET_REQUIRED",
            f"expected={sorted(expected_ids)!r}; actual={sorted(actual_ids)!r}",
        )

    if len(all_rows) != len(rows):
        extras = [
            (
                str(row.get("observer_profile_id", "") or ""),
                str(row.get("observer_id", "") or ""),
            )
            for row in all_rows
            if row not in rows
        ]
        raise VisionModelAdmissionError(
            "VISION_ADMIT_UNEXPECTED_BINDING_TOPOLOGY",
            repr(extras),
        )

    for row in rows:
        model = by_observer[str(row.get("observer_id", ""))]
        checks = {
            "model_resource_id": str(row.get("model_resource_id", "") or ""),
            "resource_revision": str(row.get("resource_revision", "") or ""),
            "artifact_sha256": str(row.get("artifact_sha256", "") or "").lower(),
        }
        expected = {
            "model_resource_id": str(model["model_resource_id"]),
            "resource_revision": str(model["resource_revision"]),
            "artifact_sha256": str(model["artifact_sha256"]).lower(),
        }
        for key, actual in checks.items():
            if actual != expected[key]:
                raise VisionModelAdmissionError(
                    "VISION_ADMIT_DEPLOYMENT_IDENTITY_DRIFT",
                    f"observer={row.get('observer_id')}; {key}: expected={expected[key]!r}; actual={actual!r}",
                )
        if str(row.get("binding_status", "") or "") != READY:
            raise VisionModelAdmissionError(
                "VISION_ADMIT_BINDING_NOT_READY",
                f"observer_id={row.get('observer_id')!r}; "
                f"issues={list(row.get('binding_issue_codes', []) or [])!r}",
            )
    rows.sort(key=lambda item: str(item.get("observer_id", "") or ""))
    return rows


def inspect_vision_model_admission_plan(
    target_blueprint_path: str | Path,
) -> dict[str, Any]:
    """Read-only VD3 plan over fresh TW6 readiness and durable RM1 facts."""

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not target.is_file():
        raise VisionModelAdmissionError(
            "VISION_ADMIT_TARGET_BLUEPRINT_NOT_FOUND",
            str(target),
        )
    deployment = _deployment_identity(target)
    context = inspect_runtime_model_admission_context(target)
    if str(context.get("readiness_overall_status", "") or "") != READY:
        raise VisionModelAdmissionError(
            "VISION_ADMIT_TW6_READINESS_REQUIRED",
            f"status={context.get('readiness_overall_status')!r}; "
            f"issues={list(context.get('readiness_issue_codes', []) or [])!r}",
        )
    rows = _validate_exact_rows(context, deployment)

    planned = []
    for row in rows:
        admitted = str(row.get("admission_state", "") or "") == ADMISSION_ADMITTED
        planned.append(
            {
                "observer_profile_id": str(row.get("observer_profile_id", "") or ""),
                "observer_id": str(row.get("observer_id", "") or ""),
                "observer_type": str(row.get("observer_type", "") or ""),
                "model_resource_id": str(row.get("model_resource_id", "") or ""),
                "resource_revision": str(row.get("resource_revision", "") or ""),
                "binding_status": str(row.get("binding_status", "") or ""),
                "admission_state": str(row.get("admission_state", "") or ""),
                "admission_revision": int(row.get("admission_revision", 0) or 0),
                "admission_id": str(row.get("admission_id", "") or ""),
                "state": "admitted" if admitted else "ready_unadmitted",
            }
        )

    admitted_count = sum(item["state"] == "admitted" for item in planned)
    pending_count = len(planned) - admitted_count
    return {
        "schema": VISION_MODEL_ADMISSION_PLAN_SCHEMA,
        "contract": VISION_MODEL_ADMISSION_CONTRACT,
        "ok": True,
        "target_blueprint_path": str(target),
        "target_blueprint_sha256": str(context.get("target_blueprint_sha256", "") or ""),
        "model_resource_id": str(deployment.get("model_resource_id", "")),
        "resource_revision": str(deployment.get("resource_revision", "")),
        "artifact_sha256": str(deployment.get("artifact_sha256", "")).lower(),
        "models": deployment_model_rows(deployment),
        "observer_profile_id": str(deployment["observer_profile_id"]),
        "observer_ids": list(deployment["observer_ids"]),
        "planned_admissions": planned,
        "binding_count": len(planned),
        "admitted_count": admitted_count,
        "ready_unadmitted_count": pending_count,
        "tw6_readiness_status": str(context.get("readiness_overall_status", "") or ""),
        "human_confirmation_required": pending_count > 0,
        "next_transition": (
            "RUNTIME_ADMISSION_EXPLICIT_CONFIRMATION"
            if pending_count > 0
            else "OBSERVE_SCENESTATE_ONCE"
        ),
        "blueprint_mutation_authority": False,
        "automatic_admission_authority": False,
        "model_load_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "runner_authority": False,
    }


def submit_vision_model_admissions(
    target_blueprint_path: str | Path,
    *,
    human_confirmed: bool,
    reason: str = "",
) -> dict[str, Any]:
    """Admit every still-pending exact VD1 slot through existing RM1/TW7."""

    if not bool(human_confirmed):
        raise VisionModelAdmissionError(
            "VISION_ADMIT_EXPLICIT_HUMAN_CONFIRMATION_REQUIRED"
        )

    plan = inspect_vision_model_admission_plan(target_blueprint_path)
    target = Path(str(plan["target_blueprint_path"])).resolve(strict=False)
    pending_ids = [
        str(item["observer_id"])
        for item in list(plan.get("planned_admissions", []) or [])
        if str(item.get("state", "") or "") != "admitted"
    ]

    transitions: list[dict[str, Any]] = []
    already_admitted: list[str] = []
    for observer_id in list(plan.get("observer_ids", []) or []):
        current = inspect_runtime_model_admission_context(target)
        deployment = _deployment_identity(target)
        rows = _validate_exact_rows(current, deployment)
        matches = [
            row
            for row in rows
            if str(row.get("observer_id", "") or "") == str(observer_id)
        ]
        if len(matches) != 1:
            raise VisionModelAdmissionError(
                "VISION_ADMIT_EXACT_SLOT_REQUIRED",
                f"observer_id={observer_id!r}; matched={len(matches)}",
            )
        row = matches[0]
        if str(row.get("admission_state", "") or "") == ADMISSION_ADMITTED:
            already_admitted.append(str(observer_id))
            continue

        result = submit_runtime_model_admission(
            target,
            action="admit",
            observer_profile_id=str(row.get("observer_profile_id", "") or ""),
            observer_id=str(row.get("observer_id", "") or ""),
            expected_target_blueprint_sha256=str(
                current.get("target_blueprint_sha256", "") or ""
            ),
            expected_model_resource_id=str(row.get("model_resource_id", "") or ""),
            expected_resource_revision=str(row.get("resource_revision", "") or ""),
            expected_artifact_sha256=str(row.get("artifact_sha256", "") or ""),
            expected_admission_revision=int(row.get("admission_revision", 0) or 0),
            reason=str(reason or "").strip(),
        )
        transitions.append(deepcopy(dict(result)))

    final_plan = inspect_vision_model_admission_plan(target)
    if int(final_plan.get("ready_unadmitted_count", 0) or 0) != 0:
        raise VisionModelAdmissionError(
            "VISION_ADMIT_POST_COMMIT_VERIFICATION_FAILED",
            f"remaining={final_plan.get('ready_unadmitted_count')!r}",
        )

    return {
        "schema": VISION_MODEL_ADMISSION_RESULT_SCHEMA,
        "contract": VISION_MODEL_ADMISSION_CONTRACT,
        "ok": True,
        "human_confirmed": True,
        "target_blueprint_path": str(target),
        "model_resource_id": str(plan["model_resource_id"]),
        "observer_profile_id": str(plan["observer_profile_id"]),
        "observer_ids": list(plan["observer_ids"]),
        "requested_pending_observer_ids": pending_ids,
        "transition_count": len(transitions),
        "transitions": transitions,
        "already_admitted_observer_ids": already_admitted,
        "final_plan": final_plan,
        "all_expected_slots_admitted": True,
        "next_transition": "OBSERVE_SCENESTATE_ONCE",
        "blueprint_mutated": False,
        "model_loaded": False,
        "model_inference": False,
        "capture_started": False,
        "input_sent": False,
        "runner_started": False,
    }


def vision_model_admission_authority_facts() -> dict[str, bool]:
    return {
        "explicit_human_guided_admission_authority": True,
        "existing_rm1_tw7_is_only_admission_writer": True,
        "fresh_tw6_readiness_required": True,
        "exact_vd1_observer_set_required": True,
        "automatic_admission_authority": False,
        "blueprint_mutation_authority": False,
        "binding_mutation_authority": False,
        "approval_mutation_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "model_load_authority": False,
        "model_inference_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }


__all__ = [
    "VISION_MODEL_ADMISSION_PLAN_SCHEMA",
    "VISION_MODEL_ADMISSION_RESULT_SCHEMA",
    "VISION_MODEL_ADMISSION_CONTRACT",
    "VisionModelAdmissionError",
    "inspect_vision_model_admission_plan",
    "submit_vision_model_admissions",
    "vision_model_admission_authority_facts",
]
