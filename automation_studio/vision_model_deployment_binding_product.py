from __future__ import annotations

"""VD2 guided binding seam for Vision Model Deployment.

This module wraps the already-sealed TW4 explicit ModelResource -> ObserverProfile
binding product for a Blueprint authored by VD1.  It removes expert-facing
identity/slot plumbing from the normal product flow while preserving TW4 as the
only writer of model_bindings and copied immutable artifacts.

One explicit human confirmation may cover all model-backed observer slots that
VD1 deliberately authored for the same approved YOLO model.  Multi-slot commits
are preflighted first and then submitted one-by-one through TW4 with a fresh
target hash before every write; there is no direct Blueprint mutation here.

This module does not approve models, author RuntimePlans, admit runtime models,
load/infer models, capture frames, send input, or run the product.
"""

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.model_binding_readiness_product import (
    READY,
    inspect_model_binding_readiness,
)
from automation_studio.model_resource_observer_profile_binding_product import (
    inspect_model_observer_binding_context,
    submit_model_observer_binding,
)
from automation_studio.vision_model_deployment_product import deployment_model_rows, inspect_multi_yolo_configuration, inspect_vision_deployment_identity


VISION_MODEL_BINDING_PLAN_SCHEMA = "vision_model_binding_plan_v0_1"
VISION_MODEL_BINDING_RESULT_SCHEMA = "vision_model_binding_result_v0_1"
VISION_MODEL_BINDING_CONTRACT = (
    "vd1_authored_observer_slots_explicit_human_confirmed_tw4_binding_fresh_cas_"
    "per_slot_tw6_readonly_postcheck_no_direct_blueprint_write_no_admission_"
    "no_model_load_no_capture_no_input_no_runner_v0_1"
)


class VisionModelBindingError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _deployment_metadata(target: Path, model_resource_id: str = "") -> dict[str, Any]:
    try:raw = inspect_vision_deployment_identity(target)
    except Exception as exc:
        raise VisionModelBindingError("VISION_BIND_TARGET_CONFIGURATION_INVALID",f"{type(exc).__name__}:{exc}") from exc
    if not isinstance(raw, Mapping) or not raw:
        raise VisionModelBindingError(
            "VISION_BIND_VD1_TARGET_REQUIRED",
            str(target),
        )
    metadata = deepcopy(dict(raw))
    if metadata.get("models"):
        models = deployment_model_rows(metadata)
        selected = [r for r in models if r["model_resource_id"] == model_resource_id] if model_resource_id else models
        if len(selected) != 1:
            raise VisionModelBindingError("VISION_BIND_EXACT_STACK_MODEL_REQUIRED", model_resource_id)
        metadata = {**metadata, **selected[0], "stack_observer_ids":metadata["observer_ids"]}
    required = (
        "identity_hash",
        "model_resource_id",
        "resource_revision",
        "artifact_sha256",
        "observer_profile_id",
        "observer_ids",
    )
    missing = [
        key
        for key in required
        if metadata.get(key) in (None, "", [])
    ]
    if missing:
        raise VisionModelBindingError(
            "VISION_BIND_VD1_METADATA_INCOMPLETE",
            ",".join(missing),
        )
    observer_ids = metadata.get("observer_ids")
    if not isinstance(observer_ids, list):
        raise VisionModelBindingError(
            "VISION_BIND_VD1_OBSERVER_IDS_INVALID",
            type(observer_ids).__name__,
        )
    normalized_ids = [str(item or "").strip() for item in observer_ids]
    if any(not item for item in normalized_ids) or len(set(normalized_ids)) != len(normalized_ids):
        raise VisionModelBindingError(
            "VISION_BIND_VD1_OBSERVER_IDS_INVALID",
            repr(observer_ids),
        )
    metadata["observer_ids"] = normalized_ids
    return metadata


def _matching_profile(
    context: Mapping[str, Any],
    *,
    observer_profile_id: str,
) -> dict[str, Any]:
    rows = [
        deepcopy(dict(item))
        for item in list(context.get("observer_profiles", []) or [])
        if str(item.get("observer_profile_id", "") or "") == str(observer_profile_id)
    ]
    if len(rows) != 1:
        raise VisionModelBindingError(
            "VISION_BIND_EXACT_OBSERVER_PROFILE_REQUIRED",
            f"observer_profile_id={observer_profile_id!r}; matched={len(rows)}",
        )
    return rows[0]


def inspect_vision_model_binding_plan(
    model_blueprint_path: str | Path,
    target_blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
) -> dict[str, Any]:
    """Read-only VD2 plan over the exact durable VD1 target and TW4 context."""

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not target.is_file():
        raise VisionModelBindingError(
            "VISION_BIND_TARGET_BLUEPRINT_NOT_FOUND",
            str(target),
        )
    deployment = _deployment_metadata(target, model_resource_id)
    exact_model_id = str(model_resource_id or deployment["model_resource_id"]).strip()
    if exact_model_id != str(deployment["model_resource_id"]):
        raise VisionModelBindingError(
            "VISION_BIND_MODEL_IDENTITY_MISMATCH",
            f"target={deployment['model_resource_id']!r}; requested={exact_model_id!r}",
        )

    context = inspect_model_observer_binding_context(
        model_blueprint_path,
        target,
        model_resource_id=exact_model_id,
    )
    exact_checks = {
        "model_resource_id": str(context.get("model_resource_id", "") or ""),
        "resource_revision": str(context.get("resource_revision", "") or ""),
        "artifact_sha256": str(context.get("artifact_sha256", "") or ""),
    }
    expected = {
        "model_resource_id": str(deployment["model_resource_id"]),
        "resource_revision": str(deployment["resource_revision"]),
        "artifact_sha256": str(deployment["artifact_sha256"]),
    }
    for key, actual in exact_checks.items():
        if actual != expected[key]:
            raise VisionModelBindingError(
                "VISION_BIND_DEPLOYMENT_IDENTITY_DRIFT",
                f"{key}: expected={expected[key]!r}; actual={actual!r}",
            )

    profile_id = str(deployment["observer_profile_id"])
    profile = _matching_profile(context, observer_profile_id=profile_id)
    if not bool(profile.get("scope_compatible", False)):
        raise VisionModelBindingError(
            "VISION_BIND_PROFILE_SCOPE_INCOMPATIBLE",
            profile_id,
        )

    observer_ids = list(deployment["observer_ids"])
    compatible_by_id = {
        str(item.get("observer_id", "") or ""): deepcopy(dict(item))
        for item in list(profile.get("compatible_observers", []) or [])
    }
    stack_observer_ids = set(deployment.get("stack_observer_ids", observer_ids))
    if set(compatible_by_id) != stack_observer_ids:
        raise VisionModelBindingError(
            "VISION_BIND_OBSERVER_TOPOLOGY_DRIFT",
            f"expected={sorted(observer_ids)!r}; compatible={sorted(compatible_by_id)!r}",
        )

    existing_by_id: dict[str, list[dict[str, Any]]] = {}
    for item in list(profile.get("model_bindings", []) or []):
        row = deepcopy(dict(item))
        existing_by_id.setdefault(
            str(row.get("observer_id", "") or ""),
            [],
        ).append(row)

    desired_scope = deepcopy(dict(profile.get("scope", {}) or {}))
    model_role = str(context.get("model_role", "") or "")
    planned: list[dict[str, Any]] = []
    conflicts: list[str] = []
    for observer_id in observer_ids:
        desired = {
            "observer_id": observer_id,
            "model_resource_id": exact_model_id,
            "model_role": model_role,
            "scope": deepcopy(desired_scope),
        }
        existing = existing_by_id.get(observer_id, [])
        if not existing:
            state = "unbound"
        elif len(existing) == 1 and existing[0] == desired:
            state = "bound_exact"
        else:
            state = "conflict"
            conflicts.append(observer_id)
        planned.append(
            {
                "observer_profile_id": profile_id,
                "observer_id": observer_id,
                "observer_type": str(
                    compatible_by_id[observer_id].get("observer_type", "") or ""
                ),
                "state": state,
                "desired_binding": desired,
            }
        )

    unknown_existing = sorted(set(existing_by_id) - stack_observer_ids)
    if unknown_existing:
        raise VisionModelBindingError(
            "VISION_BIND_UNEXPECTED_MODEL_BINDING_SLOTS",
            repr(unknown_existing),
        )

    return {
        "schema": VISION_MODEL_BINDING_PLAN_SCHEMA,
        "contract": VISION_MODEL_BINDING_CONTRACT,
        "ok": not conflicts,
        "model_blueprint_path": str(context.get("model_blueprint_path", "") or ""),
        "model_blueprint_sha256": str(context.get("model_blueprint_sha256", "") or ""),
        "model_resource_id": exact_model_id,
        "model_role": model_role,
        "resource_revision": str(context.get("resource_revision", "") or ""),
        "artifact_sha256": str(context.get("artifact_sha256", "") or ""),
        "target_blueprint_path": str(target),
        "target_blueprint_sha256": str(context.get("target_blueprint_sha256", "") or ""),
        "observer_profile_id": profile_id,
        "observer_ids": observer_ids,
        "binding_scope": desired_scope,
        "planned_bindings": planned,
        "unbound_count": sum(item["state"] == "unbound" for item in planned),
        "exact_bound_count": sum(item["state"] == "bound_exact" for item in planned),
        "conflict_count": len(conflicts),
        "conflict_observer_ids": conflicts,
        "human_confirmation_required": True,
        "next_transition": (
            "TW4_EXPLICIT_BINDING_CONFIRMATION"
            if any(item["state"] == "unbound" for item in planned)
            else "TW6_BINDING_READINESS"
        ),
        "approval_mutation_authority": False,
        "direct_blueprint_write_authority": False,
        "runtime_model_admission_authority": False,
        "model_load_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "runner_authority": False,
    }


def submit_vision_model_bindings(
    model_blueprint_path: str | Path,
    target_blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
    human_confirmed: bool,
    reason: str = "",
) -> dict[str, Any]:
    """Submit all VD1-authored model-backed slots through TW4 after one confirmation."""

    if not bool(human_confirmed):
        raise VisionModelBindingError(
            "VISION_BIND_EXPLICIT_HUMAN_CONFIRMATION_REQUIRED"
        )

    plan = inspect_vision_model_binding_plan(
        model_blueprint_path,
        target_blueprint_path,
        model_resource_id=model_resource_id,
    )
    if not bool(plan.get("ok", False)):
        raise VisionModelBindingError(
            "VISION_BIND_PLAN_BLOCKED",
            ",".join(list(plan.get("conflict_observer_ids", []) or [])),
        )

    target = Path(str(plan["target_blueprint_path"])).resolve(strict=False)
    receipts: list[dict[str, Any]] = []
    for planned in list(plan.get("planned_bindings", []) or []):
        observer_id = str(planned["observer_id"])
        # Re-inspect immediately before every TW4 submit.  The previous slot
        # changes the target Blueprint hash, so each slot gets its own fresh CAS.
        current = inspect_model_observer_binding_context(
            model_blueprint_path,
            target,
            model_resource_id=str(plan["model_resource_id"]),
        )
        profile = _matching_profile(
            current,
            observer_profile_id=str(plan["observer_profile_id"]),
        )
        receipt = submit_model_observer_binding(
            model_blueprint_path,
            target,
            observer_profile_id=str(plan["observer_profile_id"]),
            observer_id=observer_id,
            expected_model_resource_id=str(current["model_resource_id"]),
            expected_resource_revision=str(current["resource_revision"]),
            expected_artifact_sha256=str(current["artifact_sha256"]),
            expected_model_blueprint_sha256=str(current["model_blueprint_sha256"]),
            expected_target_blueprint_sha256=str(current["target_blueprint_sha256"]),
            requested_binding_scope=deepcopy(dict(profile.get("scope", {}) or {})),
            context_activation_scope_keys=(),
            require_fresh_context=True,
            reason=str(reason or "").strip(),
        )
        receipts.append(deepcopy(dict(receipt)))

    readiness = inspect_model_binding_readiness(target)
    expected_slots = set(str(item) for item in list(plan.get("observer_ids", []) or []))
    readiness_rows = [
        deepcopy(dict(item))
        for item in list(readiness.get("bindings", []) or [])
        if str(item.get("observer_profile_id", "") or "")
        == str(plan["observer_profile_id"])
        and str(item.get("observer_id", "") or "") in expected_slots
        and str(
            dict(item.get("model_resource", {}) or {}).get("model_resource_id", "")
            or ""
        )
        == str(plan["model_resource_id"])
    ]
    ready_slots = {
        str(item.get("observer_id", "") or "")
        for item in readiness_rows
        if str(item.get("status", "") or "") == READY
    }
    complete = (
        (str(readiness.get("overall_status", "") or "") == READY
         or bool(_deployment_metadata(target, str(plan["model_resource_id"])).get("models")))
        and ready_slots == expected_slots
        and len(readiness_rows) == len(expected_slots)
    )
    if not complete:
        raise VisionModelBindingError(
            "VISION_BIND_POST_COMMIT_READINESS_FAILED",
            f"overall={readiness.get('overall_status')!r}; "
            f"expected={sorted(expected_slots)!r}; ready={sorted(ready_slots)!r}; "
            f"issue_codes={list(readiness.get('issue_codes', []) or [])!r}",
        )

    final_plan = inspect_vision_model_binding_plan(
        model_blueprint_path,
        target,
        model_resource_id=str(plan["model_resource_id"]),
    )
    return {
        "schema": VISION_MODEL_BINDING_RESULT_SCHEMA,
        "contract": VISION_MODEL_BINDING_CONTRACT,
        "ok": True,
        "human_confirmed": True,
        "target_blueprint_path": str(target),
        "model_resource_id": str(plan["model_resource_id"]),
        "observer_profile_id": str(plan["observer_profile_id"]),
        "observer_ids": list(plan["observer_ids"]),
        "tw4_receipts": receipts,
        "tw4_receipt_count": len(receipts),
        "tw6_readiness": readiness,
        "all_expected_bindings_ready": True,
        "final_plan": final_plan,
        "next_transition": "RUNTIME_ADMISSION_EXPLICIT_CONFIRMATION",
        "approval_status_mutated": False,
        "direct_blueprint_write": False,
        "runtime_model_admitted": False,
        "model_loaded": False,
        "model_inference": False,
        "capture_started": False,
        "input_sent": False,
        "runner_started": False,
    }


def inspect_multi_yolo_binding_plan(target_blueprint_path: str | Path) -> dict[str, Any]:
    configuration = inspect_multi_yolo_configuration(target_blueprint_path)
    plans=[]
    for model in configuration["models"]:
        try:
            row=inspect_vision_model_binding_plan(model["model_blueprint_path"],
                target_blueprint_path, model_resource_id=model["model_resource_id"])
            row["scene_class_mappings"]=deepcopy(model["class_mappings"])
            plans.append(row)
        except Exception as exc:
            raise VisionModelBindingError("VISION_STACK_SLOT_PLAN_FAILED",
                f"{model['model_resource_id']} observers={model['observer_ids']}: {type(exc).__name__}:{exc}") from exc
    return dict(schema=VISION_MODEL_BINDING_PLAN_SCHEMA,contract=VISION_MODEL_BINDING_CONTRACT,
        ok=bool(plans) and all(p["ok"] for p in plans), models=plans,model_count=len(plans),
        observer_profile_id=plans[0]["observer_profile_id"] if plans else "",
        binding_scope=plans[0]["binding_scope"] if plans else {},
        target_blueprint_sha256=configuration["target_blueprint_sha256"],
        observer_ids=[o for p in plans for o in p["observer_ids"]],
        unbound_count=sum(p["unbound_count"] for p in plans),
        exact_bound_count=sum(p["exact_bound_count"] for p in plans),
        conflict_count=sum(p["conflict_count"] for p in plans),
        readiness=inspect_model_binding_readiness(target_blueprint_path))


def submit_multi_yolo_bindings(target_blueprint_path: str | Path, *, human_confirmed: bool,
                               expected_target_blueprint_sha256: str, reason: str = "") -> dict[str, Any]:
    if not human_confirmed:
        raise VisionModelBindingError("VISION_BIND_EXPLICIT_HUMAN_CONFIRMATION_REQUIRED")
    plan=inspect_multi_yolo_binding_plan(target_blueprint_path)
    if plan["target_blueprint_sha256"] != expected_target_blueprint_sha256:
        raise VisionModelBindingError("VISION_STACK_TARGET_CHANGED")
    if not plan["ok"]:
        raise VisionModelBindingError("VISION_BIND_PLAN_BLOCKED", str(plan))
    results=[]
    for model in plan["models"]:
        try:
            results.append(submit_vision_model_bindings(model["model_blueprint_path"], target_blueprint_path,
                model_resource_id=model["model_resource_id"], human_confirmed=True, reason=reason))
        except Exception as exc:
            # TW4 is a sequence of durable per-slot transactions. Do not claim
            # rollback or discard completed imports when a later slot fails.
            raise VisionModelBindingError("VISION_STACK_BIND_PARTIAL_OR_FAILED",
                f"model={model['model_resource_id']}; completed_models={len(results)}; "
                f"durable bindings retained, recheck/retry: {type(exc).__name__}:{exc}") from exc
    final=inspect_multi_yolo_binding_plan(target_blueprint_path)
    if final["readiness"].get("overall_status") != READY:
        raise VisionModelBindingError("VISION_STACK_READINESS_FAILED", str(final["readiness"]))
    return dict(schema=VISION_MODEL_BINDING_RESULT_SCHEMA,contract=VISION_MODEL_BINDING_CONTRACT,
                ok=True, final_plan=final, tw6_readiness=final["readiness"],
                tw4_receipt_count=sum(r["tw4_receipt_count"] for r in results), results=results,
                next_transition="RUNTIME_ADMISSION_EXPLICIT_CONFIRMATION")


def vision_model_binding_authority_facts() -> dict[str, bool]:
    return {
        "explicit_human_guided_binding_authority": True,
        "sealed_tw4_is_only_binding_writer": True,
        "fresh_per_slot_target_cas": True,
        "tw6_readonly_postcheck": True,
        "automatic_binding_authority": False,
        "approval_mutation_authority": False,
        "direct_blueprint_write_authority": False,
        "runtime_model_admission_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "model_load_authority": False,
        "model_inference_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }


__all__ = [
    "VISION_MODEL_BINDING_PLAN_SCHEMA",
    "VISION_MODEL_BINDING_RESULT_SCHEMA",
    "VISION_MODEL_BINDING_CONTRACT",
    "VisionModelBindingError",
    "inspect_vision_model_binding_plan",
    "submit_vision_model_bindings",
    "inspect_multi_yolo_binding_plan",
    "submit_multi_yolo_bindings",
    "vision_model_binding_authority_facts",
]
