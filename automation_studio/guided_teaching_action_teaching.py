from __future__ import annotations

from automation_studio.action_effect_verification import causal_verdict_matches

"""GT5 Action Teaching / Failure Diagnosis.

GT5 connects the already-sealed Guided Teaching perception/correction loop to the
existing canonical execution truth without creating a teaching runner.

One attempt is deliberately bounded:

    GT4 fresh correction verification
    -> source-neutral ActionRealizationCandidate
    -> existing generic NodeSpec/ParamSpec primitive mapping
    -> existing IntentArbiter
    -> normal Saved Blueprint v2 materialization
    -> ResidentRequestInbox
    -> ResidentApplicationHost
    -> CanonicalApplicationRunService
    -> standard compiler -> unique runtime_plan/runner.py
    -> canonical Result / Receipt projection
    -> structured GT1 action attempt + diagnosis

The service never captures frames itself, never selects an output backend, never
invokes Runner/InputService directly, and never promotes Model/Strategy/Capability
truth.  A non-dry-run attempt requires an explicitly supplied seed Blueprint so
OutputTransport / WindowBinding / policy remain authored product resources rather
than a GT5 fallback.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.action_realization import (
    ActionRealizationCandidate,
    ActionRealizationError,
    ActionRealizationPrimitiveRequirement,
    ActionRealizationService,
    build_action_realization_candidate,
)
from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_MAPPED,
    ActionRealizationPrimitiveMappingError,
    ActionRealizationPrimitiveMappingService,
    PrimitiveConnectionDraft,
    PrimitiveNodeDraft,
    PrimitiveRequirementMapping,
    build_fragment,
    resolve_unique_nodespec,
    validate_nodespec_params,
)
from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftAuthoringError,
    materialize_action_realization_fragment_draft,
    save_materialized_action_realization_fragment_draft,
)
from automation_studio.canonical_application_run_service import APPLICATION_MODE_DRY_RUN
from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
from automation_studio.guided_teaching_action_contract import (
    ACTION_CLICK,
    ACTION_DOUBLE_CLICK,
    SUPPORTED_ACTION_KINDS,
    guided_teaching_action_default_params,
    guided_teaching_action_spec,
)
from automation_studio.guided_teaching_correction_verification import (
    GuidedTeachingCorrectionVerificationError,
    GuidedTeachingCorrectionVerificationService,
)
from automation_studio.guided_teaching_product_postcondition_verification import (
    GuidedTeachingProductPostconditionVerificationError,
    guided_teaching_postcondition_contract_ref,
    normalize_guided_teaching_postcondition_contract,
)
from automation_studio.intent_arbiter import (
    RETENTION_PERSISTENT_UNTIL_TERMINAL,
    BehaviorIntentCandidate,
    arbitrate_intent_candidates,
    normalize_scene_identity,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.product_run_viewmodel import LIFECYCLE_SUCCEEDED, PRODUCT_RUN_IDENTITY_SCHEMA
from automation_studio.saved_blueprint_executable_identity import (
    SavedBlueprintExecutableIdentityError,
    capture_saved_blueprint_executable_identity,
    verify_current_saved_blueprint_executable_identity,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import (
    REQUEST_RUN_ACCEPTED,
    ResidentRequestInbox,
    ResidentRunOptions,
    ResidentRunSavedBlueprintRequest,
)
from automation_studio.teaching_session import (
    ATTEMPT_ACTION,
    STATE_ACTIVE,
    STATE_AWAITING_CORRECTION,
    STATE_AWAITING_EVIDENCE,
    STATE_DIAGNOSING,
    STATE_VERIFYING,
    TeachingSessionError,
    TeachingSessionService,
)


GUIDED_TEACHING_ACTION_TEACHING_SCHEMA = "guided_teaching_action_teaching_v0_1"
GUIDED_TEACHING_ACTION_TEACHING_CONTRACT = (
    "gt4_fresh_grounded_human_correction_plus_explicit_human_action_instruction_to_source_neutral_"
    "action_realization_then_generic_nodespec_paramspec_mapping_then_existing_intent_arbiter_then_normal_"
    "saved_blueprint_v2_then_resident_request_inbox_canonical_application_service_standard_compiler_unique_"
    "runner_result_receipt_structured_failure_diagnosis_no_second_runner_no_direct_capture_no_direct_input_"
    "no_backend_autoselection_no_silent_fallback_no_model_strategy_capability_promotion_v0_1"
)
GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND = "guided_teaching_action_instruction"
GUIDED_TEACHING_ACTION_REALIZATION_PROVIDER_ID = "guided_teaching_grounded_target_action_provider_v0_1"
GUIDED_TEACHING_ACTION_PRIMITIVE_MAPPER_ID = "guided_teaching_grounded_target_action_mapper_v0_1"


FAILURE_OBSERVATION_MISS = "observation_miss"
FAILURE_GROUNDING_MISMATCH = "grounding_mismatch"
FAILURE_TARGET_LOCALIZATION = "target_localization_uncertainty"
FAILURE_ACTION_REALIZATION = "action_realization_missing"
FAILURE_OUTPUT_DISPATCH = "output_dispatch_failed"
FAILURE_ACTION_PARAMETER = "action_parameter_or_timing_invalid"
FAILURE_POSTCONDITION = "postcondition_not_observed"
FAILURE_ENVIRONMENT_CHANGED = "environment_changed"

DEFAULT_RUN_WAIT_TIMEOUT_MS = 30_000
MAX_RUN_WAIT_TIMEOUT_MS = 120_000

NowMs = Callable[[], int]
SleepFn = Callable[[float], None]
PostconditionVerifier = Callable[[Mapping[str, Any]], Mapping[str, Any]]


class GuidedTeachingActionTeachingError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GT5_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _stable_ref(kind: str, value: Any) -> str:
    digest = sha256(_canonical_json(value).encode("utf-8")).hexdigest()
    return f"{kind}:sha256:{digest}"


def _text(value: Any, *, code: str, allow_empty: bool = False, max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingActionTeachingError(code)
    return result


def _mapping(value: Any, *, code: str, allow_empty: bool = False) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingActionTeachingError(code)
    result = deepcopy(dict(value))
    if not allow_empty and not result:
        raise GuidedTeachingActionTeachingError(code)
    try:
        _canonical_json(result)
    except Exception as exc:
        raise GuidedTeachingActionTeachingError(code, type(exc).__name__) from exc
    return result


def _screen_box(verification: Mapping[str, Any]) -> dict[str, int]:
    grounding = verification.get("grounding")
    if not isinstance(grounding, Mapping) or grounding.get("grounded") is not True:
        raise GuidedTeachingActionTeachingError("GT5_FRESH_GROUNDING_REQUIRED")
    box = grounding.get("screen_box")
    if not isinstance(box, Mapping):
        raise GuidedTeachingActionTeachingError("GT5_GROUNDED_SCREEN_BOX_REQUIRED")
    try:
        x = int(box["x"])
        y = int(box["y"])
        width = int(box["width"])
        height = int(box["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise GuidedTeachingActionTeachingError("GT5_GROUNDED_SCREEN_BOX_INVALID") from exc
    if width <= 0 or height <= 0:
        raise GuidedTeachingActionTeachingError("GT5_GROUNDED_SCREEN_BOX_INVALID")
    return {"x": x, "y": y, "width": width, "height": height}


def _source_scene_identity(verification: Mapping[str, Any]) -> dict[str, Any]:
    probe = verification.get("probe_result")
    if not isinstance(probe, Mapping):
        return normalize_scene_identity({})
    inspection = probe.get("inspection_source")
    if not isinstance(inspection, Mapping):
        return normalize_scene_identity({})
    manifest = inspection.get("source_frame_manifest")
    return normalize_scene_identity(manifest if isinstance(manifest, Mapping) else {})


def _verification_evidence_refs(verification: Mapping[str, Any], human_instruction_ref: str) -> tuple[str, ...]:
    refs: list[str] = [human_instruction_ref]
    for candidate in (
        verification.get("verification_ref"),
        verification.get("correction_evidence_ref"),
        verification.get("reobserve_probe_result_ref"),
    ):
        text = str(candidate or "").strip()
        if text and text not in refs:
            refs.append(text)
    for candidate in list(verification.get("reobserve_evidence_refs", []) or []):
        text = str(candidate or "").strip()
        if text and text not in refs:
            refs.append(text)
    return tuple(refs)


def _normalize_action_params(action_kind: str, raw: Mapping[str, Any] | None) -> dict[str, Any]:
    payload = dict(raw or {})
    spec = guided_teaching_action_spec(action_kind)
    if spec is None:
        raise GuidedTeachingActionTeachingError("GT5_ACTION_KIND_UNSUPPORTED", action_kind)
    unknown = sorted(set(payload) - set(spec.allowed_params))
    if unknown:
        raise GuidedTeachingActionTeachingError("GT5_ACTION_PARAMETER_UNSUPPORTED", ",".join(unknown))
    defaults = guided_teaching_action_default_params(action_kind)
    defaults.update(payload)
    return defaults


def _guided_teaching_capability_identity(candidate: ActionRealizationCandidate, action_kind: str) -> tuple[str, dict[str, Any]]:
    """Return a reusable capability identity from explicit taught-action semantics.

    Evidence ids, timestamps and run ids are intentionally excluded.  The export
    authored by GT5 is metadata on the same normal Saved Blueprint that is then
    executed and verified; it is not Learned Capability admission or promotion.
    """

    action_params = deepcopy(dict(candidate.support.get("action_params", {}) or {}))
    semantics = {
        "intent_family": str(candidate.semantic_action_role or "").strip(),
        "intent_signature": {
            "semantic_action_role": str(candidate.semantic_action_role or "").strip(),
            "environment_contract_id": str(candidate.environment_contract_id or "").strip(),
            "action_kind": str(action_kind or "").strip(),
            "action_params": action_params,
        },
        "preconditions": [
            {
                "kind": "guided_teaching_action_realization_precondition",
                "signature": deepcopy(candidate.precondition_signature),
            }
        ],
        "action_effect_signature": deepcopy(candidate.effect_signature),
        "applicability": {
            "environment_contract_id": str(candidate.environment_contract_id or "").strip(),
            "semantic_action_role": str(candidate.semantic_action_role or "").strip(),
            "source_kind": GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND,
            "fresh_grounded_target_required": True,
        },
        "side_effect_policy": "SEND_INPUT",
        "semantic_tags": ["guided_teaching", str(action_kind or "").strip()],
        "role_tags": ["interactive_action"],
    }
    digest = sha256(_canonical_json(semantics).encode("utf-8")).hexdigest()[:24]
    return f"capability.guided_teaching.{digest}", semantics


class GuidedTeachingActionRealizationProvider:
    provider_id = GUIDED_TEACHING_ACTION_REALIZATION_PROVIDER_ID
    source_kind = GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND

    def realize(self, source_payload: Mapping[str, Any]) -> tuple[ActionRealizationCandidate, ...]:
        payload = _mapping(source_payload, code="GT5_REALIZATION_SOURCE_PAYLOAD_REQUIRED")
        verification = _mapping(payload.get("verification"), code="GT5_REALIZATION_VERIFICATION_REQUIRED")
        if verification.get("verified") is not True:
            raise ActionRealizationError("GT5_REALIZATION_FRESH_VERIFICATION_REQUIRED")
        action_kind = str(payload.get("action_kind", "") or "").strip()
        if action_kind not in SUPPORTED_ACTION_KINDS:
            raise ActionRealizationError("GT5_ACTION_REALIZATION_UNSUPPORTED_ACTION", action_kind)
        human_instruction_ref = str(payload.get("human_instruction_ref", "") or "").strip()
        if not human_instruction_ref:
            raise ActionRealizationError("GT5_HUMAN_ACTION_INSTRUCTION_REF_REQUIRED")
        box = _screen_box(verification)
        evidence_refs = _verification_evidence_refs(verification, human_instruction_ref)
        requirement = ActionRealizationPrimitiveRequirement.create(
            requirement_family="guided_teaching_fresh_grounded_target_action",
            evidence_refs=evidence_refs,
        )
        corrected = verification.get("corrected_reference")
        artifact_role = str(corrected.get("artifact_role", "") or "desktop_full") if isinstance(corrected, Mapping) else "desktop_full"
        return (
            build_action_realization_candidate(
                source_kind=self.source_kind,
                source_evidence_refs=evidence_refs,
                environment_contract_id=f"guided_teaching.screen_grounded.{artifact_role}.v0_1",
                semantic_action_role=f"guided_teaching.{action_kind}_grounded_target",
                precondition_signature={
                    "human_instruction_present": True,
                    "fresh_correction_verification": True,
                    "screen_grounding": True,
                    "screen_box": box,
                },
                effect_signature={
                    "requested_action": action_kind,
                    "effect_claim": "canonical_action_attempt_submitted_to_fresh_grounded_target_only",
                    "external_postcondition_claimed": False,
                },
                primitive_requirements=(requirement,),
                ambiguities=(),
                support={
                    "gt4_verification_ref": str(verification.get("verification_ref", "") or ""),
                    "fresh_grounded_screen_box": box,
                    "action_params": _normalize_action_params(action_kind, payload.get("action_params") if isinstance(payload.get("action_params"), Mapping) else {}),
                },
                provenance={
                    "source": "guided_teaching_gt5",
                    "human_instruction_ref": human_instruction_ref,
                    "correction_evidence_ref": str(verification.get("correction_evidence_ref", "") or ""),
                    "reobserve_probe_result_ref": str(verification.get("reobserve_probe_result_ref", "") or ""),
                    "private_chain_of_thought_included": False,
                },
            ),
        )


class GuidedTeachingActionPrimitiveMapper:
    mapper_id = GUIDED_TEACHING_ACTION_PRIMITIVE_MAPPER_ID
    source_kind = GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND

    def map_candidate(
        self,
        candidate: ActionRealizationCandidate,
        source_payload: Mapping[str, Any],
        *,
        registry: NodeRegistry,
    ) -> tuple[PrimitiveRequirementMapping, ...]:
        realized = GuidedTeachingActionRealizationProvider().realize(source_payload)
        if len(realized) != 1 or realized[0].candidate_id != candidate.candidate_id:
            raise ActionRealizationPrimitiveMappingError("GT5_REALIZATION_CANDIDATE_IDENTITY_MISMATCH")
        verification = _mapping(source_payload.get("verification"), code="GT5_MAPPING_VERIFICATION_REQUIRED")
        action_kind = str(source_payload.get("action_kind", "") or "").strip()
        box = _screen_box(verification)
        x = int(box["x"] + box["width"] // 2)
        y = int(box["y"] + box["height"] // 2)
        evidence_refs = tuple(candidate.source_evidence_refs)

        target_spec = resolve_unique_nodespec(
            registry,
            runtime_op="target_point",
            required_capabilities=("target_node", "coordinate_sensitive"),
        )
        action_contract = guided_teaching_action_spec(action_kind)
        if action_contract is None:
            raise ActionRealizationPrimitiveMappingError("GT5_ACTION_REALIZATION_UNSUPPORTED_ACTION", action_kind)
        action_spec = resolve_unique_nodespec(
            registry,
            runtime_op=action_contract.runtime_op,
            required_capabilities=action_contract.required_capabilities,
        )
        target_params = validate_nodespec_params(
            target_spec,
            {
                "x": x,
                "y": y,
                "coordinate_space": "screen",
                "source_label": "guided_teaching_fresh_grounding",
            },
        )
        action_params = validate_nodespec_params(
            action_spec,
            _normalize_action_params(
                action_kind,
                source_payload.get("action_params") if isinstance(source_payload.get("action_params"), Mapping) else {},
            ),
        )
        target_node = PrimitiveNodeDraft(
            local_id="target",
            nodespec_id=target_spec.spec_id,
            runtime_op=str(target_spec.runtime.op),
            params=target_params,
            evidence_refs=evidence_refs,
        )
        action_node = PrimitiveNodeDraft(
            local_id="action",
            nodespec_id=action_spec.spec_id,
            runtime_op=str(action_spec.runtime.op),
            params=action_params,
            evidence_refs=evidence_refs,
        )
        target_outputs = {item.name: item for item in target_spec.outputs}
        action_inputs = {item.name: item for item in action_spec.inputs}
        for source_port, target_port, expected_layer, expected_type in (
            (str(target_spec.runtime.output_success), str(action_spec.runtime.input_exec), "exec", "exec"),
            ("target", "target", "data", "action_target"),
        ):
            source = target_outputs.get(source_port)
            target = action_inputs.get(target_port)
            if source is None or target is None:
                raise ActionRealizationPrimitiveMappingError("GT5_NODESPEC_PORT_CONTRACT_MISSING")
            if source.layer != expected_layer or target.layer != expected_layer:
                raise ActionRealizationPrimitiveMappingError("GT5_NODESPEC_PORT_LAYER_MISMATCH")
            if source.port_type != expected_type or target.port_type != expected_type:
                raise ActionRealizationPrimitiveMappingError("GT5_NODESPEC_PORT_TYPE_MISMATCH")
        fragment = build_fragment(
            primitive_family=f"guided_teaching_{action_kind}_fresh_grounded_target",
            nodes=(target_node, action_node),
            connections=(
                PrimitiveConnectionDraft(
                    "target",
                    str(target_spec.runtime.output_success),
                    "action",
                    str(action_spec.runtime.input_exec),
                    "exec",
                    "exec",
                ),
                PrimitiveConnectionDraft("target", "target", "action", "target", "data", "action_target"),
            ),
            entry_local_id="target",
            entry_port=str(target_spec.runtime.input_exec),
            success_local_id="action",
            success_port=str(action_spec.runtime.output_success),
            evidence_summary={
                "source": "guided_teaching_gt5",
                "action_kind": action_kind,
                "screen_center": {"x": x, "y": y},
                "source_screen_box": box,
                "fresh_grounding_required": True,
                "fixed_test_coordinate_rule_used": False,
                "software_specific_rule_used": False,
            },
        )
        requirement = candidate.primitive_requirements[0]
        return (
            PrimitiveRequirementMapping(
                requirement_id=requirement.requirement_id,
                mapping_status=MAPPING_STATUS_MAPPED,
                primitive_family=fragment.primitive_family,
                evidence_refs=evidence_refs,
                fragment=fragment,
                diagnostics=(),
                provenance={
                    "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
                    "screen_point_source": "fresh_gt4_grounding_bbox_center",
                    "backend_selection_performed": False,
                    "software_specific_rule_used": False,
                },
            ),
        )


def _classify_failed_verification(verification: Mapping[str, Any]) -> tuple[str, str]:
    probe = verification.get("probe_result")
    outcome = str(probe.get("outcome", "") or "") if isinstance(probe, Mapping) else ""
    if outcome == "NOT_RECOGNIZED":
        return FAILURE_OBSERVATION_MISS, "GT5_FRESH_PRE_ACTION_OBSERVATION_MISS"
    if outcome == "RECOGNIZED_NOT_GROUNDED":
        return FAILURE_GROUNDING_MISMATCH, "GT5_FRESH_PRE_ACTION_GROUNDING_MISMATCH"
    grounding = verification.get("grounding")
    if isinstance(grounding, Mapping) and grounding.get("grounded") is not True:
        return FAILURE_TARGET_LOCALIZATION, "GT5_FRESH_PRE_ACTION_TARGET_LOCALIZATION_UNPROVEN"
    return FAILURE_ENVIRONMENT_CHANGED, "GT5_FRESH_PRE_ACTION_VERIFICATION_FAILED"


class GuidedTeachingActionTeachingService:
    """Bounded GT5 orchestrator over existing cognition, authoring and canonical run seams."""

    second_runner = False
    direct_capture_authority = False
    direct_input_authority = False
    direct_runner_authority = False
    runtime_plan_construction_authority = False
    output_backend_selection_authority = False
    silent_fallback = False
    model_promotion_authority = False
    strategy_memory_mutation_authority = False
    learned_capability_promotion_authority = False
    learning_promotion_authority = False

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        correction_verification_service: GuidedTeachingCorrectionVerificationService,
        request_inbox: ResidentRequestInbox,
        resident_host: ResidentApplicationHost,
        materialization_root: str | Path,
        registry: NodeRegistry | None = None,
        postcondition_verifier: PostconditionVerifier | None = None,
        now_ms: NowMs | None = None,
        sleep_fn: SleepFn | None = None,
    ) -> None:
        self._teaching = teaching_session_service
        self._verification = correction_verification_service
        self._inbox = request_inbox
        self._host = resident_host
        self._root = Path(materialization_root).expanduser().resolve(strict=False)
        self._registry = registry or default_registry()
        self._postcondition_verifier = postcondition_verifier
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._sleep = sleep_fn or time.sleep
        self._realization = ActionRealizationService((GuidedTeachingActionRealizationProvider(),))
        self._mapping = ActionRealizationPrimitiveMappingService(
            self._registry, (GuidedTeachingActionPrimitiveMapper(),)
        )
        self._lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
            "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
            "available": True,
            "supported_action_kinds": sorted(SUPPORTED_ACTION_KINDS),
            "fresh_gt4_verification_required_before_each_attempt": True,
            "action_realization_service_reused": True,
            "intent_arbiter_reused": True,
            "normal_saved_blueprint_v2_required": True,
            "resident_request_inbox_reused": True,
            "canonical_application_service_reused": True,
            "standard_compiler_required": True,
            "unique_runner_required": True,
            "non_dry_run_requires_explicit_seed_blueprint": True,
            "postcondition_verifier_available": self._postcondition_verifier is not None,
            "typed_postcondition_contract_supported": True,
            "fresh_postcondition_required_for_typed_contract": True,
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_construction_authority": False,
            "output_backend_selection_authority": False,
            "silent_fallback": False,
            "second_runner": False,
            "model_promotion_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_promotion_authority": False,
            "learning_promotion_authority": False,
        }

    def _session(self, session_id: str) -> dict[str, Any]:
        snapshot = self._teaching.snapshot(session_id=session_id)
        if not snapshot.get("found"):
            raise GuidedTeachingActionTeachingError("GT5_TEACHING_SESSION_NOT_FOUND")
        session = dict(snapshot.get("session") or {})
        if session.get("terminal"):
            raise GuidedTeachingActionTeachingError("GT5_TEACHING_SESSION_TERMINAL")
        return session

    def _transition_to_diagnosing(self, session_id: str) -> dict[str, Any]:
        session = self._session(session_id)
        state = str(session.get("state", "") or "")
        if state == STATE_DIAGNOSING:
            return session
        if state in {STATE_AWAITING_CORRECTION, STATE_AWAITING_EVIDENCE, STATE_VERIFYING}:
            session = self._teaching.transition(
                session_id=session_id,
                to_state=STATE_ACTIVE,
                reason_code="GT5_PREPARE_STRUCTURED_FAILURE_DIAGNOSIS",
                expected_revision=int(session["session_revision"]),
            )
            state = STATE_ACTIVE
        if state != STATE_ACTIVE:
            raise GuidedTeachingActionTeachingError("GT5_TEACHING_SESSION_STATE_INVALID", state)
        return self._teaching.transition(
            session_id=session_id,
            to_state=STATE_DIAGNOSING,
            reason_code="GT5_ACTION_ATTEMPT_DIAGNOSIS_STARTED",
            expected_revision=int(session["session_revision"]),
        )

    def _record_failure(
        self,
        *,
        session_id: str,
        human_instruction_ref: str,
        failure_kind: str,
        reason_code: str,
        evidence_refs: tuple[str, ...],
        result_payload: Mapping[str, Any],
        summary: str,
    ) -> dict[str, Any]:
        result_ref = _stable_ref("teaching-action-attempt-result", result_payload)
        session = self._session(session_id)
        session = self._teaching.record_attempt(
            session_id=session_id,
            attempt_kind=ATTEMPT_ACTION,
            outcome="FAILED",
            subject_ref=human_instruction_ref,
            result_ref=result_ref,
            evidence_refs=evidence_refs,
            reason_code=reason_code,
            expected_revision=int(session["session_revision"]),
        )
        attempt_ref = str(session["attempts"][-1]["attempt_id"])
        session = self._transition_to_diagnosing(session_id)
        session = self._teaching.record_diagnosis(
            session_id=session_id,
            attempt_ref=attempt_ref,
            failure_kind=failure_kind,
            reason_code=reason_code,
            evidence_refs=evidence_refs,
            summary=summary,
            expected_revision=int(session["session_revision"]),
        )
        session = self._teaching.transition(
            session_id=session_id,
            to_state=STATE_AWAITING_CORRECTION,
            reason_code="GT5_ACTION_ATTEMPT_REQUIRES_CORRECTION",
            expected_revision=int(session["session_revision"]),
        )
        return {"result_ref": result_ref, "teaching_session": session}

    def _wait_terminal(self, run_id: str, timeout_ms: int) -> Any:
        deadline = time.monotonic() + timeout_ms / 1000.0
        latest = self._host.snapshot(run_id)
        while latest is None or not latest.terminal:
            if time.monotonic() >= deadline:
                try:
                    self._host.command(run_id, "cancel", reason="GT5_CANONICAL_RUN_WAIT_TIMEOUT")
                except Exception:
                    pass
                raise GuidedTeachingActionTeachingError("GT5_CANONICAL_RUN_WAIT_TIMEOUT")
            self._sleep(0.01)
            latest = self._host.snapshot(run_id)
        return latest

    def attempt(
        self,
        *,
        session_id: str,
        bundle_id: str,
        human_instruction_ref: str,
        action_kind: str,
        action_params: Mapping[str, Any] | None = None,
        seed_blueprint_path: str | Path | None = None,
        execution_mode: str = APPLICATION_MODE_DRY_RUN,
        operator_confirmed_real_input: bool = False,
        operator_confirmed_target_preparation: bool = False,
        emergency_stop_armed: bool = False,
        human_takeover_priority: bool = False,
        minimum_similarity: float = 0.98,
        expected_project_revision: int | None = None,
        expected_session_revision: int | None = None,
        expected_postcondition_ref: str = "",
        expected_postcondition: Mapping[str, Any] | None = None,
        run_wait_timeout_ms: int = DEFAULT_RUN_WAIT_TIMEOUT_MS,
    ) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            raise GuidedTeachingActionTeachingError("GT5_ACTION_ATTEMPT_ALREADY_ACTIVE")
        try:
            session_id = _text(session_id, code="GT5_SESSION_ID_REQUIRED")
            bundle_id = _text(bundle_id, code="GT5_BUNDLE_ID_REQUIRED")
            human_instruction_ref = _text(human_instruction_ref, code="GT5_HUMAN_ACTION_INSTRUCTION_REF_REQUIRED")
            action_kind = _text(action_kind, code="GT5_ACTION_KIND_REQUIRED")
            raw_action_params = dict(action_params or {}) if isinstance(action_params, Mapping) or action_params is None else None
            if raw_action_params is None:
                raise GuidedTeachingActionTeachingError("GT5_ACTION_PARAMS_OBJECT_REQUIRED")
            mode = _text(execution_mode, code="GT5_EXECUTION_MODE_REQUIRED")
            postcondition_ref = _text(expected_postcondition_ref, code="GT5_POSTCONDITION_REF_INVALID", allow_empty=True)
            typed_postcondition: dict[str, Any] = {}
            typed_postcondition_ref = ""
            if expected_postcondition is not None:
                try:
                    typed_postcondition = normalize_guided_teaching_postcondition_contract(expected_postcondition)
                    typed_postcondition_ref = guided_teaching_postcondition_contract_ref(typed_postcondition)
                except GuidedTeachingProductPostconditionVerificationError as exc:
                    raise GuidedTeachingActionTeachingError("GT5_TYPED_POSTCONDITION_INVALID", exc.code) from exc
                if not postcondition_ref:
                    postcondition_ref = typed_postcondition_ref
            if isinstance(run_wait_timeout_ms, bool):
                raise GuidedTeachingActionTeachingError("GT5_RUN_WAIT_TIMEOUT_INVALID")
            timeout_ms = int(run_wait_timeout_ms)
            if timeout_ms < 1 or timeout_ms > MAX_RUN_WAIT_TIMEOUT_MS:
                raise GuidedTeachingActionTeachingError("GT5_RUN_WAIT_TIMEOUT_INVALID")
            if mode != APPLICATION_MODE_DRY_RUN and not seed_blueprint_path:
                raise GuidedTeachingActionTeachingError("GT5_NON_DRY_RUN_EXPLICIT_SEED_BLUEPRINT_REQUIRED")
            self._session(session_id)

            try:
                verification = self._verification.verify(
                    bundle_id=bundle_id,
                    minimum_similarity=minimum_similarity,
                    expected_project_revision=expected_project_revision,
                    expected_session_revision=expected_session_revision,
                )
            except GuidedTeachingCorrectionVerificationError as exc:
                failure_kind = FAILURE_ENVIRONMENT_CHANGED
                reason_code = "GT5_PRE_ACTION_ENVIRONMENT_OR_CORRECTION_CHANGED"
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=failure_kind,
                    reason_code=reason_code,
                    evidence_refs=(human_instruction_ref,),
                    result_payload={"stage": "fresh_verification", "error": str(exc)},
                    summary="Fresh pre-action correction verification could not be reproduced against the current environment.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "fresh_verification",
                    "failure_kind": failure_kind,
                    "reason": reason_code,
                    **failure,
                    **self.status(),
                }

            evidence_refs = _verification_evidence_refs(verification, human_instruction_ref)
            if verification.get("verified") is not True:
                failure_kind, reason_code = _classify_failed_verification(verification)
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=failure_kind,
                    reason_code=reason_code,
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "fresh_verification", "verification": verification},
                    summary="The target was not freshly recognized and screen-grounded, so no action was materialized or submitted.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "fresh_verification",
                    "failure_kind": failure_kind,
                    "reason": reason_code,
                    "verification": verification,
                    **failure,
                    **self.status(),
                }

            try:
                _screen_box(verification)
            except GuidedTeachingActionTeachingError as exc:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_TARGET_LOCALIZATION,
                    reason_code="GT5_FRESH_PRE_ACTION_TARGET_LOCALIZATION_UNPROVEN",
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "fresh_verification", "error": str(exc)},
                    summary="Fresh recognition was present but an actionable screen-localized target could not be proven.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "fresh_verification",
                    "failure_kind": FAILURE_TARGET_LOCALIZATION,
                    "reason": "GT5_FRESH_PRE_ACTION_TARGET_LOCALIZATION_UNPROVEN",
                    **failure,
                    **self.status(),
                }

            source_payload = {
                "verification": verification,
                "human_instruction_ref": human_instruction_ref,
                "action_kind": action_kind,
                "action_params": raw_action_params,
            }
            try:
                realization_result = self._realization.realize(
                    source_kind=GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND,
                    source_payload=source_payload,
                )
                if len(realization_result.candidates) != 1:
                    raise GuidedTeachingActionTeachingError("GT5_ACTION_REALIZATION_EXACTLY_ONE_CANDIDATE_REQUIRED")
                candidate = realization_result.candidates[0]
                mapping_result = self._mapping.map_candidate(candidate=candidate, source_payload=source_payload)
                if len(mapping_result.mappings) != 1 or mapping_result.mappings[0].fragment is None:
                    raise GuidedTeachingActionTeachingError("GT5_ACTION_REALIZATION_MAPPING_UNRESOLVED")
                fragment = mapping_result.mappings[0].fragment
            except (ActionRealizationError, ActionRealizationPrimitiveMappingError, GuidedTeachingActionTeachingError) as exc:
                text = str(exc)
                failure_kind = FAILURE_ACTION_PARAMETER if "PARAM" in text or "TIMING" in text else FAILURE_ACTION_REALIZATION
                reason_code = (
                    "GT5_ACTION_PARAMETER_OR_TIMING_INVALID"
                    if failure_kind == FAILURE_ACTION_PARAMETER
                    else "GT5_ACTION_REALIZATION_MISSING"
                )
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=failure_kind,
                    reason_code=reason_code,
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "action_realization", "error": text},
                    summary="The explicit taught action could not be resolved into one generic NodeSpec/ParamSpec fragment.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "action_realization",
                    "failure_kind": failure_kind,
                    "reason": reason_code,
                    **failure,
                    **self.status(),
                }

            now = int(self._now_ms())
            scene_identity = _source_scene_identity(verification)
            intent_candidate = BehaviorIntentCandidate(
                candidate_id="gt5.intent." + sha256(
                    _canonical_json({"candidate_id": candidate.candidate_id, "scene_identity": scene_identity, "now": now}).encode("utf-8")
                ).hexdigest()[:24],
                intent_kind="guided_teaching_action",
                priority=100,
                utility=0,
                payload={
                    "realization_candidate_id": candidate.candidate_id,
                    "action_kind": action_kind,
                    "verification_ref": str(verification.get("verification_ref", "") or ""),
                },
                source_evidence_ids=evidence_refs,
                dedupe_key=f"gt5:{session_id}:{candidate.candidate_id}",
                created_at_ms=now,
                semantic_kind="guided_teaching_action",
                scene_identity=scene_identity,
                observed_at_ms=now,
                confidence=float((verification.get("recognition") or {}).get("confidence", 0.0) or 0.0),
                retention_policy=RETENTION_PERSISTENT_UNTIL_TERMINAL,
            )
            arbitration = arbitrate_intent_candidates(
                (intent_candidate,),
                now_ms=now,
                scene_fresh=True,
                current_scene_identity=scene_identity,
            )
            if arbitration.outcome != "selected" or arbitration.selected_candidate_id != intent_candidate.candidate_id:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_ACTION_REALIZATION,
                    reason_code="GT5_INTENT_ARBITER_DID_NOT_SELECT_ACTION",
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "intent_arbitration", "arbitration": arbitration.to_dict()},
                    summary="The existing IntentArbiter did not admit the taught action candidate.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "intent_arbitration",
                    "failure_kind": FAILURE_ACTION_REALIZATION,
                    "reason": "GT5_INTENT_ARBITER_DID_NOT_SELECT_ACTION",
                    "arbitration": arbitration.to_dict(),
                    **failure,
                    **self.status(),
                }

            self._root.mkdir(parents=True, exist_ok=True)
            target_path = self._root / f"gt5_{session_id.replace(':', '_').replace('/', '_')}_{uuid.uuid4().hex}.blueprint_v2.json"
            try:
                draft = materialize_action_realization_fragment_draft(
                    fragment,
                    self._registry,
                    target_path=target_path,
                    project_name=f"GT5 Guided Teaching {action_kind}",
                    source_candidate_id=candidate.candidate_id,
                    environment_contract_id=candidate.environment_contract_id,
                    semantic_action_role=candidate.semantic_action_role,
                    capability_id=_guided_teaching_capability_identity(candidate, action_kind)[0],
                    typed_input_ports=(
                        {
                            "port_id": "invoke",
                            "direction": "input",
                            "edge_kind": "exec",
                            "port_type": "exec",
                            "required": True,
                            "multiple": False,
                        },
                    ),
                    typed_output_ports=(
                        {
                            "port_id": "completed",
                            "direction": "output",
                            "edge_kind": "exec",
                            "port_type": "exec",
                            "required": False,
                            "multiple": False,
                        },
                    ),
                    side_effect_policy="SEND_INPUT",
                    seed_blueprint_path=seed_blueprint_path,
                    realization_source_kind=GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND,
                    source_authoring_provenance={
                        "gt5": True,
                        "session_id": session_id,
                        "human_instruction_ref": human_instruction_ref,
                        "verification_ref": str(verification.get("verification_ref", "") or ""),
                        "arbitration_revision": arbitration.arbitration_revision,
                        "explicit_execution_mode": mode,
                        "backend_selected_by_gt5": False,
                        "private_chain_of_thought_included": False,
                        "capability_semantics": _guided_teaching_capability_identity(candidate, action_kind)[1],
                    },
                )
                save_materialized_action_realization_fragment_draft(draft, self._registry)
            except BlueprintDraftAuthoringError as exc:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_ACTION_REALIZATION,
                    reason_code="GT5_NORMAL_BLUEPRINT_MATERIALIZATION_FAILED",
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "blueprint_materialization", "error": str(exc)},
                    summary="The taught action could not be materialized as a normal Saved Blueprint v2 project.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "blueprint_materialization",
                    "failure_kind": FAILURE_ACTION_REALIZATION,
                    "reason": "GT5_NORMAL_BLUEPRINT_MATERIALIZATION_FAILED",
                    **failure,
                    **self.status(),
                }

            try:
                pinned_executable_identity = capture_saved_blueprint_executable_identity(target_path)
            except SavedBlueprintExecutableIdentityError as exc:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_ACTION_REALIZATION,
                    reason_code="GT5_VERIFIED_EXECUTABLE_IDENTITY_PIN_FAILED",
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "blueprint_identity_pin", "error": exc.code},
                    summary="The normal Saved Blueprint could not be pinned to exact bytes and canonical product identity before canonical submission.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "blueprint_identity_pin",
                    "failure_kind": FAILURE_ACTION_REALIZATION,
                    "reason": "GT5_VERIFIED_EXECUTABLE_IDENTITY_PIN_FAILED",
                    **failure,
                    **self.status(),
                }

            before_scene_state: dict[str, Any] = {}
            before_observation_context: dict[str, Any] = {}
            before_application_boundary: dict[str, Any] = {}
            if typed_postcondition:
                before_application_boundary = SceneStatePostconditionVerifier.application_boundary(self._host)
                before_observation_context = SceneStatePostconditionVerifier.observation_context(self._host)
                try:
                    before_observation = self._host.observe_environment_fresh_once()
                except Exception:
                    before_observation = {}
                if hasattr(before_observation, "to_dict"):
                    before_observation = before_observation.to_dict()
                if isinstance(before_observation, Mapping) and before_observation.get("ok") is True:
                    before_scene_state = deepcopy(dict(before_observation.get("scene_state") or {}))
            def revalidate_causal_baseline() -> None:
                if typed_postcondition:
                    SceneStatePostconditionVerifier.revalidate_application_boundary(self._host, before_application_boundary)
            run_options = ResidentRunOptions(
                max_steps=None,
                run_timeout_ms=timeout_ms,
                execution_mode=mode,
                operator_confirmed_real_input=bool(operator_confirmed_real_input),
                operator_confirmed_target_preparation=bool(operator_confirmed_target_preparation),
                emergency_stop_armed=bool(emergency_stop_armed),
                human_takeover_priority=bool(human_takeover_priority),
                source_surface="guided_teaching_gt5",
            )
            submission = self._inbox.submit(
                ResidentRunSavedBlueprintRequest(project_path=target_path, run=run_options,
                    request_admission_check=revalidate_causal_baseline,
                    execution_admission_check=revalidate_causal_baseline)
            )
            if not submission.accepted or submission.reason != REQUEST_RUN_ACCEPTED:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_OUTPUT_DISPATCH,
                    reason_code="GT5_CANONICAL_PRODUCT_SUBMISSION_REJECTED",
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "canonical_submission", "submission": submission.to_dict()},
                    summary="The normal Saved Blueprint did not enter the existing canonical Resident product run boundary.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "canonical_submission",
                    "failure_kind": FAILURE_OUTPUT_DISPATCH,
                    "reason": "GT5_CANONICAL_PRODUCT_SUBMISSION_REJECTED",
                    "submission": submission.to_dict(),
                    "blueprint_path": str(target_path),
                    **failure,
                    **self.status(),
                }

            try:
                terminal = self._wait_terminal(str(submission.host_submission.get("run_id", "") or ""), timeout_ms)
            except GuidedTeachingActionTeachingError as exc:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_OUTPUT_DISPATCH,
                    reason_code=exc.code,
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "canonical_run", "error": str(exc)},
                    summary="The canonical product run did not reach a bounded terminal state in time.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "canonical_run",
                    "failure_kind": FAILURE_OUTPUT_DISPATCH,
                    "reason": exc.code,
                    **failure,
                    **self.status(),
                }

            terminal_blueprint_identity_schema = str(getattr(terminal, "blueprint_identity_schema", "") or "")
            terminal_blueprint_identity = str(getattr(terminal, "blueprint_identity", "") or "")
            executable_identity_confirmed = False
            executable_identity_error = ""
            try:
                verify_current_saved_blueprint_executable_identity(target_path, pinned_executable_identity)
                executable_identity_confirmed = bool(
                    terminal_blueprint_identity_schema == PRODUCT_RUN_IDENTITY_SCHEMA
                    and terminal_blueprint_identity == pinned_executable_identity["blueprint_identity"]
                )
                if not executable_identity_confirmed:
                    executable_identity_error = "GT5_CANONICAL_PRODUCT_BLUEPRINT_IDENTITY_MISMATCH"
            except SavedBlueprintExecutableIdentityError as exc:
                executable_identity_error = f"GT5_VERIFIED_EXECUTABLE_IDENTITY_DRIFT:{exc.code}"

            run_payload = {
                "run_id": terminal.run_id,
                "lifecycle_state": terminal.lifecycle_state,
                "terminal_reason": terminal.terminal_reason,
                "result_summary": list(terminal.result_summary),
                "receipt_summary": list(terminal.receipt_summary),
                "blueprint_path": str(target_path),
                "verified_executable_identity": deepcopy(pinned_executable_identity),
                "executable_identity_pinned_before_submission": True,
                "terminal_executable_identity_confirmed": bool(executable_identity_confirmed),
                "terminal_blueprint_identity_schema": terminal_blueprint_identity_schema,
                "terminal_blueprint_identity": terminal_blueprint_identity,
                "canonical_product_service": True,
                "unique_runner": True,
                "second_runner": False,
            }
            if terminal.lifecycle_state != LIFECYCLE_SUCCEEDED:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_OUTPUT_DISPATCH,
                    reason_code="GT5_CANONICAL_ACTION_RUN_FAILED",
                    evidence_refs=evidence_refs,
                    result_payload={"stage": "canonical_run", "run": run_payload},
                    summary="The taught action reached the canonical product path but the canonical run did not succeed.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "canonical_run",
                    "failure_kind": FAILURE_OUTPUT_DISPATCH,
                    "reason": "GT5_CANONICAL_ACTION_RUN_FAILED",
                    "run": run_payload,
                    **failure,
                    **self.status(),
                }

            if not executable_identity_confirmed:
                failure = self._record_failure(
                    session_id=session_id,
                    human_instruction_ref=human_instruction_ref,
                    failure_kind=FAILURE_OUTPUT_DISPATCH,
                    reason_code="GT5_VERIFIED_EXECUTABLE_IDENTITY_MISMATCH",
                    evidence_refs=evidence_refs,
                    result_payload={
                        "stage": "verified_executable_identity",
                        "run": run_payload,
                        "identity_error": executable_identity_error,
                    },
                    summary="The canonical run succeeded, but its compiled Blueprint identity or current exact Saved Blueprint bytes no longer match the identity pinned before submission.",
                )
                return {
                    "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                    "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                    "ok": False,
                    "stage": "verified_executable_identity",
                    "failure_kind": FAILURE_OUTPUT_DISPATCH,
                    "reason": "GT5_VERIFIED_EXECUTABLE_IDENTITY_MISMATCH",
                    "identity_error": executable_identity_error,
                    "run": run_payload,
                    **failure,
                    **self.status(),
                }

            postcondition_requested = bool(postcondition_ref or typed_postcondition)
            postcondition = {
                "requested": postcondition_requested,
                "expected_postcondition_ref": postcondition_ref,
                "verification_contract": deepcopy(typed_postcondition),
                "verification_contract_ref": typed_postcondition_ref,
                "typed_contract": bool(typed_postcondition),
                "observed": None,
                "evidence_refs": [],
                "verification_result": {},
                "reason": "GT5_POSTCONDITION_NOT_REQUESTED" if not postcondition_requested else "",
            }
            if postcondition_requested:
                if self._postcondition_verifier is None:
                    postcondition.update(observed=False, reason="GT5_POSTCONDITION_VERIFIER_UNAVAILABLE")
                else:
                    observed = self._postcondition_verifier(
                        {
                            "session_id": session_id,
                            "expected_postcondition_ref": postcondition_ref,
                            "expected_postcondition": deepcopy(typed_postcondition),
                            "human_instruction_ref": human_instruction_ref,
                            "verification": verification,
                            "run": run_payload,
                            "run_wait_timeout_ms": timeout_ms,
                            "before_scene_state": before_scene_state,
                            "before_observation_context": before_observation_context,
                        }
                    )
                    if not isinstance(observed, Mapping):
                        observed = {"observed": False, "reason": "GT5_POSTCONDITION_VERIFIER_RESULT_INVALID"}
                    observed_mapping = deepcopy(dict(observed))
                    observed_contract = observed_mapping.get("verification_contract")
                    if typed_postcondition:
                        if not isinstance(observed_contract, Mapping) or dict(observed_contract) != typed_postcondition:
                            observed_mapping = {
                                "observed": False,
                                "reason": "GT5_POSTCONDITION_VERIFIER_CONTRACT_MISMATCH",
                                "evidence_refs": [],
                            }
                        elif observed_mapping.get("observed") is True and (
                                not causal_verdict_matches(observed_mapping.get("causal_verification"),
                                    run_id=run_payload["run_id"], action_id=run_payload["run_id"], effect_contract=typed_postcondition)
                                or observed_mapping.get("causal_verification", {}).get("outcome") != "CONFIRMED"):
                            observed_mapping.update(observed=False, reason="GT5_CAUSALLY_ADMISSIBLE_EFFECT_REQUIRED")
                    postcondition.update(
                        observed=bool(observed_mapping.get("observed", False)),
                        evidence_refs=[str(item) for item in list(observed_mapping.get("evidence_refs", []) or []) if str(item).strip()],
                        verification_result=observed_mapping,
                        reason=str(observed_mapping.get("reason", "") or ("GT5_POSTCONDITION_OBSERVED" if observed_mapping.get("observed") else "GT5_POSTCONDITION_NOT_OBSERVED")),
                    )
                if postcondition["observed"] is not True:
                    post_refs = tuple(dict.fromkeys((*evidence_refs, postcondition_ref, *postcondition["evidence_refs"])))
                    failure = self._record_failure(
                        session_id=session_id,
                        human_instruction_ref=human_instruction_ref,
                        failure_kind=FAILURE_POSTCONDITION,
                        reason_code="GT5_POSTCONDITION_NOT_OBSERVED",
                        evidence_refs=post_refs,
                        result_payload={"stage": "postcondition", "run": run_payload, "postcondition": postcondition},
                        summary="Canonical action dispatch succeeded, but the requested postcondition was not observed by the supplied existing evidence verifier.",
                    )
                    return {
                        "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                        "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                        "ok": False,
                        "stage": "postcondition",
                        "failure_kind": FAILURE_POSTCONDITION,
                        "reason": "GT5_POSTCONDITION_NOT_OBSERVED",
                        "run": run_payload,
                        "postcondition": postcondition,
                        **failure,
                        **self.status(),
                    }

            success_payload = {
                "stage": "completed",
                "session_id": session_id,
                "human_instruction_ref": human_instruction_ref,
                "action_kind": action_kind,
                "realization_candidate_id": candidate.candidate_id,
                "fragment_id": fragment.fragment_id,
                "arbitration_revision": arbitration.arbitration_revision,
                "verification_ref": str(verification.get("verification_ref", "") or ""),
                "run": run_payload,
                "postcondition": postcondition,
            }
            result_ref = _stable_ref("teaching-action-attempt-result", success_payload)
            session = self._session(session_id)
            session = self._teaching.record_attempt(
                session_id=session_id,
                attempt_kind=ATTEMPT_ACTION,
                outcome="SUCCEEDED",
                subject_ref=human_instruction_ref,
                result_ref=result_ref,
                evidence_refs=tuple(dict.fromkeys((*evidence_refs, *postcondition["evidence_refs"]))),
                reason_code="GT5_CANONICAL_ACTION_ATTEMPT_SUCCEEDED",
                expected_revision=int(session["session_revision"]),
            )
            return {
                "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
                "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
                "ok": True,
                "stage": "completed",
                "reason": "GT5_CANONICAL_ACTION_ATTEMPT_SUCCEEDED",
                "failure_kind": "",
                "verification": verification,
                "realization": realization_result.to_dict(),
                "mapping": mapping_result.to_dict(),
                "arbitration": arbitration.to_dict(),
                "blueprint_path": str(target_path),
                "run": run_payload,
                "postcondition": postcondition,
                "result_ref": result_ref,
                "action_evidence": deepcopy(success_payload),
                "teaching_session": session,
                **self.status(),
            }
        finally:
            self._lock.release()


__all__ = [
    "GUIDED_TEACHING_ACTION_TEACHING_SCHEMA",
    "GUIDED_TEACHING_ACTION_TEACHING_CONTRACT",
    "GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND",
    "ACTION_CLICK",
    "ACTION_DOUBLE_CLICK",
    "SUPPORTED_ACTION_KINDS",
    "GuidedTeachingActionTeachingError",
    "GuidedTeachingActionRealizationProvider",
    "GuidedTeachingActionPrimitiveMapper",
    "GuidedTeachingActionTeachingService",
]
