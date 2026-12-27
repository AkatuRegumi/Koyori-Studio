from __future__ import annotations

"""Resident-owned bounded activation of one RA2 observation request.

This application-layer mediator converts an already-issued RA2
``REQUEST_OBSERVATION`` proposal into exactly one call to the existing Resident
observation authority, verifies that the returned SceneState is fresh and newer,
and then performs at most one brand-new RA2 activation.

It deliberately owns no Capture producer, FrameLease, RuntimePlan, Runner,
Controller, InputOwnership, Arbiter submission, background worker, retry loop, or
execution authority.  Observation remains owned by ResidentEnvironmentContext.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from typing import Any, Callable, Mapping, Sequence

from automation_studio.cognition_activation_ingress import (
    ACTIVATION_RA2,
    CognitionActivationIngress,
    CognitionActivationResult,
)
from automation_studio.scene_state_source import compare_scene_state_recency


RA2_BOUNDED_OBSERVATION_ACTIVATION_SCHEMA = "ra2_bounded_observation_activation_v0_1"
RA2_BOUNDED_OBSERVATION_ACTIVATION_CONTRACT = (
    "resident_owned_exactly_one_fresh_observation_then_at_most_one_new_ra2_activation_"
    "proposal_only_no_capture_ownership_no_framelease_no_runtime_no_input_v0_1"
)

RA2_OBSERVATION_NOT_REQUESTED = "RA2_OBSERVATION_NOT_REQUESTED"
RA2_OBSERVATION_REQUEST_RETAINED = "RA2_OBSERVATION_REQUEST_RETAINED"
RA2_OBSERVATION_ACTIVATED = "RA2_OBSERVATION_ACTIVATED"
RA2_OBSERVATION_ACTIVATION_FAILED = "RA2_OBSERVATION_ACTIVATION_FAILED"
RA2_OBSERVATION_RESULT_INVALID = "RA2_OBSERVATION_RESULT_INVALID"
RA2_OBSERVATION_SCENE_MISSING = "RA2_OBSERVATION_SCENE_MISSING"
RA2_OBSERVATION_SCENE_NOT_FRESH = "RA2_OBSERVATION_SCENE_NOT_FRESH"
RA2_OBSERVATION_SCENE_NOT_NEWER = "RA2_OBSERVATION_SCENE_NOT_NEWER"

ObservationProvider = Callable[[], Any]


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _json_ref(prefix: str, value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"{prefix}:sha256:{sha256(encoded).hexdigest()}"


def _activation_mapping(value: CognitionActivationResult | Mapping[str, Any]) -> dict[str, Any]:
    payload = _mapping(value)
    if not payload:
        raise RuntimeError("RA2_COGNITION_ACTIVATION_RESULT_INVALID")
    return payload


def _ra2_disposition(activation: Mapping[str, Any]) -> str:
    ra2 = activation.get("ra2_result")
    return _stable_text(dict(ra2).get("disposition")) if isinstance(ra2, Mapping) else ""


@dataclass(frozen=True, slots=True)
class RA2BoundedObservationActivationResult:
    ok: bool
    activated: bool
    reason: str
    source_ref: str
    ra2_result: Mapping[str, Any] = field(default_factory=dict)
    initial_activation: Mapping[str, Any] = field(default_factory=dict)
    reactivation: Mapping[str, Any] = field(default_factory=dict)
    observation_requested: bool = False
    observation_performed: bool = False
    observation_attempt_count: int = 0
    observation_reason: str = ""
    observation_ref: str = ""
    observation_recency: Mapping[str, Any] = field(default_factory=dict)
    fresh_scene_verified: bool = False
    ra2_reactivation_count: int = 0
    observation_budget_exhausted: bool = False
    schema: str = RA2_BOUNDED_OBSERVATION_ACTIVATION_SCHEMA
    contract: str = RA2_BOUNDED_OBSERVATION_ACTIVATION_CONTRACT
    activation_kind: str = ACTIVATION_RA2
    proposal_only: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    runner_authority: bool = False
    controller_authority: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    framelease_authority: bool = False
    arbiter_submission: bool = False
    automatic_retry: bool = False
    background_thread_present: bool = False
    second_capture_producer: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "activation_kind": ACTIVATION_RA2,
            "ok": bool(self.ok),
            "activated": bool(self.activated),
            "reason": str(self.reason),
            "source_ref": str(self.source_ref),
            "ra2_result": dict(self.ra2_result or {}),
            "initial_activation": dict(self.initial_activation or {}),
            "reactivation": dict(self.reactivation or {}),
            "observation_requested": bool(self.observation_requested),
            "observation_performed": bool(self.observation_performed),
            "observation_attempt_count": int(self.observation_attempt_count),
            "observation_reason": str(self.observation_reason),
            "observation_ref": str(self.observation_ref),
            "observation_recency": dict(self.observation_recency or {}),
            "fresh_scene_verified": bool(self.fresh_scene_verified),
            "ra2_reactivation_count": int(self.ra2_reactivation_count),
            "observation_budget_exhausted": bool(self.observation_budget_exhausted),
            "proposal_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "framelease_authority": False,
            "arbiter_submission": False,
            "automatic_retry": False,
            "background_thread_present": False,
            "second_capture_producer": False,
        }


class ResidentRA2BoundedObservationActivation:
    """Bridge one RA2 observation proposal through Resident observation ownership.

    One invocation has a hard observation budget of either zero or one and may
    perform at most one RA2 reactivation.  There is intentionally no loop and no
    implicit retry when the fresh observation fails or the second RA2 activation
    still asks for more evidence.
    """

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    controller_authority = False
    input_authority = False
    capture_authority = False
    framelease_authority = False
    arbiter_submission = False
    automatic_retry = False
    background_thread_present = False
    second_capture_producer = False

    def __init__(
        self,
        *,
        cognition_ingress: CognitionActivationIngress,
        fresh_observation_provider: ObservationProvider,
    ) -> None:
        if not hasattr(cognition_ingress, "consume_current_scene_ambiguity"):
            raise ValueError("RA2_COGNITION_INGRESS_REQUIRED")
        if not callable(fresh_observation_provider):
            raise ValueError("RA2_FRESH_OBSERVATION_PROVIDER_REQUIRED")
        self._ingress = cognition_ingress
        self._fresh_observation_provider = fresh_observation_provider

    def activate(
        self,
        *,
        scene_state: Mapping[str, Any],
        goal_ref: str,
        subject_ref: str,
        confidence_threshold: float = 0.70,
        semantic_terms: Sequence[str] = (),
        allow_one_observation: bool = True,
    ) -> RA2BoundedObservationActivationResult:
        initial = self._ingress.consume_current_scene_ambiguity(
            scene_state=scene_state,
            goal_ref=goal_ref,
            subject_ref=subject_ref,
            confidence_threshold=confidence_threshold,
            semantic_terms=semantic_terms,
        )
        initial_map = _activation_mapping(initial)
        initial_ra2 = dict(initial_map.get("ra2_result", {}) or {})
        initial_disposition = _ra2_disposition(initial_map)
        requested = initial_disposition == "REQUEST_OBSERVATION"

        if not requested:
            return RA2BoundedObservationActivationResult(
                ok=bool(initial_map.get("ok", False)),
                activated=bool(initial_map.get("activated", False)),
                reason=_stable_text(initial_map.get("reason")) or RA2_OBSERVATION_NOT_REQUESTED,
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=False,
            )

        if not allow_one_observation:
            return RA2BoundedObservationActivationResult(
                ok=bool(initial_map.get("ok", False)),
                activated=bool(initial_map.get("activated", False)),
                reason=RA2_OBSERVATION_REQUEST_RETAINED,
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_budget_exhausted=True,
            )

        # Hard bound: exactly one provider invocation, never a loop/retry.
        try:
            observed_raw = self._fresh_observation_provider()
        except Exception as exc:
            return RA2BoundedObservationActivationResult(
                ok=False,
                activated=bool(initial_map.get("activated", False)),
                reason=(
                    f"{RA2_OBSERVATION_ACTIVATION_FAILED}:"
                    f"{type(exc).__name__}:{_stable_text(exc)[:256]}"
                ),
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_performed=True,
                observation_attempt_count=1,
                observation_budget_exhausted=True,
            )
        observed = _mapping(observed_raw)
        if not observed:
            return RA2BoundedObservationActivationResult(
                ok=False,
                activated=bool(initial_map.get("activated", False)),
                reason=f"{RA2_OBSERVATION_ACTIVATION_FAILED}:{RA2_OBSERVATION_RESULT_INVALID}",
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_performed=True,
                observation_attempt_count=1,
                observation_budget_exhausted=True,
            )

        observation_reason = _stable_text(observed.get("reason"))
        observation_scene = observed.get("scene_state")
        observation_scene = dict(observation_scene) if isinstance(observation_scene, Mapping) else {}
        observation_ok = observed.get("ok") is True
        observation_ref = _json_ref(
            "resident-ra2-observation",
            {
                "reason": observation_reason,
                "session_id": _stable_text(observed.get("observation_session_id")),
                "frame_id": _stable_text(observation_scene.get("frame_id")),
                "observed_at_ms": observation_scene.get("observed_at_ms", 0),
            },
        )
        if not observation_ok:
            return RA2BoundedObservationActivationResult(
                ok=False,
                activated=bool(initial_map.get("activated", False)),
                reason=f"{RA2_OBSERVATION_ACTIVATION_FAILED}:{observation_reason or RA2_OBSERVATION_RESULT_INVALID}",
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_performed=True,
                observation_attempt_count=1,
                observation_reason=observation_reason,
                observation_ref=observation_ref,
                observation_budget_exhausted=True,
            )
        if not observation_scene:
            return RA2BoundedObservationActivationResult(
                ok=False,
                activated=bool(initial_map.get("activated", False)),
                reason=f"{RA2_OBSERVATION_ACTIVATION_FAILED}:{RA2_OBSERVATION_SCENE_MISSING}",
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_performed=True,
                observation_attempt_count=1,
                observation_reason=observation_reason,
                observation_ref=observation_ref,
                observation_budget_exhausted=True,
            )

        recency = compare_scene_state_recency(scene_state, observation_scene)
        recency_payload = recency.to_dict()
        if observation_scene.get("fresh") is not True:
            return RA2BoundedObservationActivationResult(
                ok=False,
                activated=bool(initial_map.get("activated", False)),
                reason=f"{RA2_OBSERVATION_ACTIVATION_FAILED}:{RA2_OBSERVATION_SCENE_NOT_FRESH}",
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_performed=True,
                observation_attempt_count=1,
                observation_reason=observation_reason,
                observation_ref=observation_ref,
                observation_recency=recency_payload,
                observation_budget_exhausted=True,
            )
        if not recency.is_newer:
            return RA2BoundedObservationActivationResult(
                ok=False,
                activated=bool(initial_map.get("activated", False)),
                reason=f"{RA2_OBSERVATION_ACTIVATION_FAILED}:{RA2_OBSERVATION_SCENE_NOT_NEWER}:{recency.reason}",
                source_ref=_stable_text(initial_map.get("source_ref")),
                ra2_result=initial_ra2,
                initial_activation=initial_map,
                observation_requested=True,
                observation_performed=True,
                observation_attempt_count=1,
                observation_reason=observation_reason,
                observation_ref=observation_ref,
                observation_recency=recency_payload,
                observation_budget_exhausted=True,
            )

        reactivation = self._ingress.consume_current_scene_ambiguity(
            scene_state=observation_scene,
            goal_ref=goal_ref,
            subject_ref=subject_ref,
            confidence_threshold=confidence_threshold,
            semantic_terms=semantic_terms,
        )
        reactivation_map = _activation_mapping(reactivation)
        final_ra2 = dict(reactivation_map.get("ra2_result", {}) or {})
        return RA2BoundedObservationActivationResult(
            ok=bool(reactivation_map.get("ok", False)),
            activated=bool(reactivation_map.get("activated", False)),
            reason=_stable_text(reactivation_map.get("reason")) or RA2_OBSERVATION_ACTIVATED,
            source_ref=_stable_text(reactivation_map.get("source_ref")),
            ra2_result=final_ra2,
            initial_activation=initial_map,
            reactivation=reactivation_map,
            observation_requested=True,
            observation_performed=True,
            observation_attempt_count=1,
            observation_reason=observation_reason,
            observation_ref=observation_ref,
            observation_recency=recency_payload,
            fresh_scene_verified=True,
            ra2_reactivation_count=1,
            observation_budget_exhausted=True,
        )


__all__ = [
    "RA2_BOUNDED_OBSERVATION_ACTIVATION_SCHEMA",
    "RA2_BOUNDED_OBSERVATION_ACTIVATION_CONTRACT",
    "RA2_OBSERVATION_NOT_REQUESTED",
    "RA2_OBSERVATION_REQUEST_RETAINED",
    "RA2_OBSERVATION_ACTIVATED",
    "RA2_OBSERVATION_ACTIVATION_FAILED",
    "RA2_OBSERVATION_RESULT_INVALID",
    "RA2_OBSERVATION_SCENE_MISSING",
    "RA2_OBSERVATION_SCENE_NOT_FRESH",
    "RA2_OBSERVATION_SCENE_NOT_NEWER",
    "RA2BoundedObservationActivationResult",
    "ResidentRA2BoundedObservationActivation",
]
