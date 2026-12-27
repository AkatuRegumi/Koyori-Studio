from __future__ import annotations

"""Guided-Teaching compatibility adapter over source-neutral postcondition verification.

GT5 keeps its stable public reason/schema vocabulary, while the actual exact-run
handoff, fresh Resident observation, lineage recheck and predicate evaluation live in
``scene_state_postcondition_verification`` so Guided Teaching, gameplay verification
and autonomous Player-1 practice do not grow separate predicate engines.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Callable, Mapping

from automation_studio.scene_state_postcondition_verification import (
    DEFAULT_HOST_HANDOFF_TIMEOUT_MS,
    MAX_HOST_HANDOFF_TIMEOUT_MS,
    SceneStatePostconditionVerificationError,
    SceneStatePostconditionVerifier,
    normalize_scene_state_postcondition_contract,
)


GUIDED_TEACHING_PRODUCT_POSTCONDITION_SCHEMA = "guided_teaching_product_postcondition_verification_v0_1"
GUIDED_TEACHING_PRODUCT_POSTCONDITION_CONTRACT = (
    "typed_canonical_scene_state_verification_contract_plus_exact_source_run_terminal_handoff_plus_"
    "fresh_resident_observation_plus_post_observation_run_lineage_recheck_no_second_capture_no_runner_"
    "no_input_no_learning_mutation_v0_1"
)

NowMs = Callable[[], int]
SleepFn = Callable[[float], None]
MonotonicFn = Callable[[], float]


class GuidedTeachingProductPostconditionVerificationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GT5_PRODUCT_POSTCONDITION_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _sha256_ref(prefix: str, value: Any) -> str:
    digest = sha256(_canonical_json(value).encode("utf-8")).hexdigest()
    return f"{prefix}:sha256:{digest}"


def normalize_guided_teaching_postcondition_contract(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize GT5 input through the shared source-neutral semantic contract."""

    if not isinstance(payload, Mapping):
        raise GuidedTeachingProductPostconditionVerificationError(
            "GT5_TYPED_POSTCONDITION_OBJECT_REQUIRED"
        )
    try:
        return normalize_scene_state_postcondition_contract(payload)
    except SceneStatePostconditionVerificationError as exc:
        if exc.code == "SCENE_POSTCONDITION_FRESHNESS_REQUIRED":
            code = "GT5_TYPED_POSTCONDITION_FRESHNESS_REQUIRED"
            detail = code
        else:
            code = "GT5_TYPED_POSTCONDITION_CONTRACT_INVALID"
            detail = str(exc)
        raise GuidedTeachingProductPostconditionVerificationError(code, detail) from exc


def guided_teaching_postcondition_contract_ref(payload: Mapping[str, Any]) -> str:
    normalized = normalize_guided_teaching_postcondition_contract(payload)
    return _sha256_ref("guided-teaching-postcondition", normalized)


_GENERIC_TO_GT5_REASON = {
    "SCENE_POSTCONDITION_REQUEST_INVALID": "GT5_PRODUCT_POSTCONDITION_REQUEST_INVALID",
    "SCENE_POSTCONDITION_SOURCE_RUN_ID_REQUIRED": "GT5_POSTCONDITION_SOURCE_RUN_ID_REQUIRED",
    "SCENE_POSTCONDITION_TYPED_CONTRACT_REQUIRED": "GT5_TYPED_POSTCONDITION_CONTRACT_REQUIRED",
    "SCENE_POSTCONDITION_DIFFERENT_RUN_ACTIVE": "GT5_POSTCONDITION_DIFFERENT_RUN_ACTIVE",
    "SCENE_POSTCONDITION_SOURCE_RUN_LINEAGE_LOST": "GT5_POSTCONDITION_SOURCE_RUN_LINEAGE_LOST",
    "SCENE_POSTCONDITION_HOST_HANDOFF_TIMEOUT": "GT5_POSTCONDITION_HOST_HANDOFF_TIMEOUT",
    "SCENE_POSTCONDITION_FRESH_OBSERVATION_FAILED": "GT5_POSTCONDITION_FRESH_OBSERVATION_FAILED",
    "SCENE_POSTCONDITION_FRESH_OBSERVATION_UNAVAILABLE": "GT5_POSTCONDITION_FRESH_OBSERVATION_UNAVAILABLE",
    "SCENE_POSTCONDITION_SOURCE_RUN_LINEAGE_CHANGED_DURING_OBSERVATION": "GT5_POSTCONDITION_SOURCE_RUN_LINEAGE_CHANGED_DURING_OBSERVATION",
    "SCENE_POSTCONDITION_SCENE_STATE_REQUIRED": "GT5_POSTCONDITION_SCENE_STATE_REQUIRED",
    "SCENE_POSTCONDITION_SCENE_STATE_NOT_FRESH": "GT5_POSTCONDITION_FRESH_OBSERVATION_UNAVAILABLE",
    "SCENE_POSTCONDITION_OBSERVED": "GT5_TYPED_POSTCONDITION_OBSERVED",
    "SCENE_POSTCONDITION_NOT_OBSERVED": "GT5_TYPED_POSTCONDITION_NOT_OBSERVED",
    "SCENE_POSTCONDITION_TYPED_OBJECT_REQUIRED": "GT5_TYPED_POSTCONDITION_OBJECT_REQUIRED",
    "SCENE_POSTCONDITION_CONTRACT_INVALID": "GT5_TYPED_POSTCONDITION_CONTRACT_INVALID",
    "SCENE_POSTCONDITION_FRESHNESS_REQUIRED": "GT5_TYPED_POSTCONDITION_FRESHNESS_REQUIRED",
}


class GuidedTeachingProductPostconditionVerifier:
    """Stable GT5 adapter over the shared source-neutral verifier."""

    direct_capture_authority = False
    direct_input_authority = False
    direct_runner_authority = False
    runtime_plan_authority = False
    learning_mutation_authority = False
    second_capture_producer = False
    second_runner = False

    def __init__(
        self,
        resident_host: Any,
        *,
        now_ms: NowMs | None = None,
        sleep_fn: SleepFn | None = None,
        monotonic_fn: MonotonicFn | None = None,
        host_handoff_timeout_ms: int = DEFAULT_HOST_HANDOFF_TIMEOUT_MS,
        source_neutral_verifier: SceneStatePostconditionVerifier | None = None,
    ) -> None:
        self._delegate = source_neutral_verifier or SceneStatePostconditionVerifier(
            resident_host,
            now_ms=now_ms,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
            host_handoff_timeout_ms=host_handoff_timeout_ms,
        )

    def status(self) -> dict[str, Any]:
        shared = self._delegate.status()
        return {
            "schema": GUIDED_TEACHING_PRODUCT_POSTCONDITION_SCHEMA,
            "contract": GUIDED_TEACHING_PRODUCT_POSTCONDITION_CONTRACT,
            "available": True,
            "typed_scene_state_contract": True,
            "fresh_observation_required": True,
            "exact_source_run_terminal_handoff_required": True,
            "post_observation_run_lineage_recheck": True,
            "source_neutral_verifier_contract": str(shared.get("contract", "") or ""),
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "learning_mutation_authority": False,
            "second_capture_producer": False,
            "second_runner": False,
        }

    def verify(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        # Shared verifier owns observe_environment_fresh_once and the exact
        # active_run_id / last_terminal_run_id lineage checks.  Keeping those names
        # visible here also documents the historical IC3 contract this adapter keeps.
        if not isinstance(payload, Mapping):
            return {
                "schema": GUIDED_TEACHING_PRODUCT_POSTCONDITION_SCHEMA,
                "contract": GUIDED_TEACHING_PRODUCT_POSTCONDITION_CONTRACT,
                "observed": False,
                "reason": "GT5_PRODUCT_POSTCONDITION_REQUEST_INVALID",
                "source_run_id": "",
                "verification_contract": {},
                "verification_contract_ref": "",
                "fresh_observation": False,
                "evidence_refs": [],
                "diagnostics": {},
                "direct_capture_authority": False,
                "direct_input_authority": False,
                "direct_runner_authority": False,
                "runtime_plan_authority": False,
                "learning_mutation_authority": False,
                "second_capture_producer": False,
                "second_runner": False,
            }
        run = payload.get("run") if isinstance(payload.get("run"), Mapping) else {}
        run_id = str(run.get("run_id", "") or "").strip()
        raw_contract = payload.get("expected_postcondition")

        if isinstance(raw_contract, Mapping) and bool(raw_contract):
            try:
                normalized_contract = normalize_guided_teaching_postcondition_contract(raw_contract)
            except GuidedTeachingProductPostconditionVerificationError as exc:
                return {
                    "schema": GUIDED_TEACHING_PRODUCT_POSTCONDITION_SCHEMA,
                    "contract": GUIDED_TEACHING_PRODUCT_POSTCONDITION_CONTRACT,
                    "observed": False,
                    "reason": exc.code,
                    "source_run_id": run_id,
                    "verification_contract": {},
                    "verification_contract_ref": "",
                    "fresh_observation": False,
                    "evidence_refs": [],
                    "diagnostics": {"detail": exc.detail},
                    "direct_capture_authority": False,
                    "direct_input_authority": False,
                    "direct_runner_authority": False,
                    "runtime_plan_authority": False,
                    "learning_mutation_authority": False,
                    "second_capture_producer": False,
                    "second_runner": False,
                }
            shared_payload = {"run": dict(run), "expected_postcondition": normalized_contract}
        else:
            normalized_contract = {}
            shared_payload = {"run": dict(run), "expected_postcondition": raw_contract}
        if isinstance(payload.get("before_scene_state"), Mapping):
            shared_payload["before_scene_state"] = deepcopy(
                dict(payload.get("before_scene_state") or {})
            )
        if isinstance(payload.get("before_observation_context"), Mapping):
            shared_payload["before_observation_context"] = deepcopy(dict(payload["before_observation_context"]))
        if isinstance(payload.get("bound_target"), Mapping):
            shared_payload["bound_target"] = deepcopy(dict(payload["bound_target"]))

        result = dict(self._delegate.verify(shared_payload) or {})
        reason = _GENERIC_TO_GT5_REASON.get(
            str(result.get("reason", "") or ""),
            str(result.get("reason", "") or "") or "GT5_PRODUCT_POSTCONDITION_ERROR",
        )
        contract = dict(result.get("verification_contract") or normalized_contract or {})
        observation_identity = dict(result.get("observation_identity") or {})
        evidence_refs = (
            [_sha256_ref("guided-teaching-postcondition-observation", observation_identity)]
            if observation_identity
            else []
        )
        return {
            "schema": GUIDED_TEACHING_PRODUCT_POSTCONDITION_SCHEMA,
            "contract": GUIDED_TEACHING_PRODUCT_POSTCONDITION_CONTRACT,
            "observed": bool(result.get("observed", False)),
            "reason": reason,
            "source_run_id": str(result.get("source_run_id", run_id) or ""),
            "verification_contract": deepcopy(contract),
            "verification_contract_ref": (
                guided_teaching_postcondition_contract_ref(contract) if contract else ""
            ),
            "scene_path": str(result.get("scene_path", "") or ""),
            "operator": str(result.get("operator", "") or ""),
            "expected": deepcopy(result.get("expected")),
            "actual": deepcopy(result.get("actual")),
            "before_actual": deepcopy(result.get("before_actual")),
            "after_actual": deepcopy(result.get("after_actual")),
            "transition_delta": deepcopy(result.get("transition_delta")),
            "transition": bool(result.get("transition", False)),
            "path_found": bool(result.get("path_found", False)),
            "fresh_observation": bool(result.get("fresh_observation", False)),
            "observation_identity": observation_identity,
            "scene_state": deepcopy(result.get("scene_state")),
            "samples": deepcopy(result.get("samples")),
            "causal_verification": deepcopy(dict(result.get("causal_verification") or {})),
            "outcome": str(result.get("outcome", "OBSERVATION_UNCERTAIN")),
            "evidence_refs": evidence_refs,
            "diagnostics": deepcopy(dict(result.get("diagnostics") or {})),
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "learning_mutation_authority": False,
            "second_capture_producer": False,
            "second_runner": False,
        }

    __call__ = verify


__all__ = [
    "DEFAULT_HOST_HANDOFF_TIMEOUT_MS",
    "GUIDED_TEACHING_PRODUCT_POSTCONDITION_CONTRACT",
    "GUIDED_TEACHING_PRODUCT_POSTCONDITION_SCHEMA",
    "GuidedTeachingProductPostconditionVerificationError",
    "GuidedTeachingProductPostconditionVerifier",
    "guided_teaching_postcondition_contract_ref",
    "normalize_guided_teaching_postcondition_contract",
]
