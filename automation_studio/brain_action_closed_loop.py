from __future__ import annotations

"""BE5 canonical brain-action closed loop.

This module is the local body-side closure for one BE4 ACTION_PROPOSAL. A brain
proposal is never executable by itself. A product-owned binding must explicitly
admit the pending work against a fresh BE1 projection. Only then may BE5 call the
existing application run owner, which admits the bound Saved Blueprint and uses
the Canonical Product Run Service, standard compiler and unique Runner.

Verification is read from generic canonical Result/Receipt structures rather than
from a fixed validation-node identity. Formal RuntimePlan wait semantics remain
enabled. The terminal attempt is projected back to BE1 as one RECENT_ACTION_RESULT
so the next brain turn can replan. BE5 does not import or
call RuntimePlan/Runner/InputService directly, refresh capture, write memory,
mutate SceneState/CognitiveState, admit capabilities, or own a background loop.
"""

from copy import deepcopy
from automation_studio.action_effect_verification import (
    canonical_result_verification,
    terminal_receipt_truth,
)
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.brain_context_projection import (
    BrainContextProjection,
    BrainContextSourceFact,
    create_brain_context_source_fact,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_LIVE_AUTO,
    ApplicationRunOwner,
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunRequest,
)
from automation_studio.blueprint_runtime_product import CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY


BRAIN_ACTION_CLOSED_LOOP_CONTRACT = (
    "be5_product_owned_action_binding_exact_saved_blueprint_sha256_fresh_be1_grounding_"
    "explicit_local_admission_canonical_product_run_standard_compiler_unique_runner_existing_"
    "generic_result_receipt_verification_preserve_runtimeplan_wait_terminal_attempt_to_recent_"
    "action_result_for_replan_effect_uncertainty_no_direct_brain_runtimeplan_runner_input_capture_"
    "memory_scene_cognitive_capability_trust_network_second_runtime_background_scheduler_or_"
    "automatic_retry_v0_2"
)
BRAIN_ACTION_BINDING_SCHEMA = "brain_action_product_binding_v0_1"
BRAIN_ACTION_ADMISSION_SCHEMA = "brain_action_local_admission_v0_1"
BRAIN_ACTION_RESULT_SCHEMA = "brain_action_closed_loop_result_v0_1"
BRAIN_ACTION_CLOSED_LOOP_DIAGNOSTICS_SCHEMA = "brain_action_closed_loop_diagnostics_v0_1"

ACTION_ROUTE_OWNER = "canonical_product.action_candidate_admission"
ACTION_WORK_KIND = "ACTION_PROPOSAL"
ADMISSION_STATUS = "LOCAL_CANONICAL_ACTION_ADMITTED"
RESULT_VERIFIED = "VERIFIED"
RESULT_FAILED = "FAILED"
RESULT_EFFECT_UNKNOWN = "EFFECT_UNKNOWN"
VERIFICATION_KIND = "SEMANTIC_ACTIVE_GOAL_RESOLVED"


class BrainActionClosedLoopError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _text(value: Any, *, code: str, limit: int = 1024, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit or any(ord(ch) < 9 for ch in result):
        raise BrainActionClosedLoopError(code)
    return result


def _resolve_under(root: Path, raw: str) -> Path:
    path = Path(raw)
    resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise BrainActionClosedLoopError("BE5_BINDING_PATH_OUTSIDE_PROJECT_ROOT") from exc
    return resolved


@dataclass(frozen=True, slots=True)
class BrainActionProductBinding:
    binding_id: str
    project_path: str
    project_sha256: str
    verification_kind: str = VERIFICATION_KIND
    allowed_goal_refs: tuple[str, ...] = ()
    schema: str = BRAIN_ACTION_BINDING_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "binding_id": self.binding_id,
            "project_path": self.project_path,
            "project_sha256": self.project_sha256,
            "verification_kind": self.verification_kind,
            "allowed_goal_refs": list(self.allowed_goal_refs),
            "product_owned": True,
            "provider_mutable": False,
            "brain_selects_project_path": False,
        }


@dataclass(frozen=True, slots=True)
class BrainActionLocalAdmission:
    admission_id: str
    session_id: str
    work_ref: str
    route_ticket_id: str
    binding_id: str
    project_path: str
    project_sha256: str
    projection_digest: str
    current_evidence_refs: tuple[str, ...]
    proposal_evidence_refs: tuple[str, ...]
    admitted_at_ms: int
    expires_at_ms: int
    schema: str = BRAIN_ACTION_ADMISSION_SCHEMA
    contract: str = BRAIN_ACTION_CLOSED_LOOP_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "admission_status": ADMISSION_STATUS,
            "admission_id": self.admission_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "route_ticket_id": self.route_ticket_id,
            "binding_id": self.binding_id,
            "project_path": self.project_path,
            "project_sha256": self.project_sha256,
            "projection_digest": self.projection_digest,
            "current_evidence_refs": list(self.current_evidence_refs),
            "proposal_evidence_refs": list(self.proposal_evidence_refs),
            "admitted_at_ms": self.admitted_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "product_owned": True,
            "provider_mutable": False,
            "brain_execution_authority": False,
            "direct_input_authority": False,
            "canonical_product_path_required": True,
        }


@dataclass(frozen=True, slots=True)
class BrainActionClosedLoopResult:
    result_id: str
    session_id: str
    work_ref: str
    admission_id: str
    binding_id: str
    run_id: str
    status: str
    verified: bool
    terminal_reason: str
    error: str
    semantic_goal_id: str
    semantic_terminal_reason: str
    result_evidence_refs: tuple[str, ...]
    receipt_digest: str
    completed_at_ms: int
    execution_completed: bool = False
    effect_known: bool = False
    retry_safe: bool = False
    verification_source: str = ""
    terminal_cleanup_receipt: Mapping[str, Any] = field(default_factory=dict)
    schema: str = BRAIN_ACTION_RESULT_SCHEMA
    contract: str = BRAIN_ACTION_CLOSED_LOOP_CONTRACT
    # Local UI evidence only. Deliberately excluded from to_dict / Brain facts.
    local_execution_evidence: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "result_id": self.result_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "admission_id": self.admission_id,
            "binding_id": self.binding_id,
            "run_id": self.run_id,
            "status": self.status,
            "verified": self.verified,
            "terminal_reason": self.terminal_reason,
            "error": self.error,
            "semantic_goal_id": self.semantic_goal_id,
            "semantic_terminal_reason": self.semantic_terminal_reason,
            "result_evidence_refs": list(self.result_evidence_refs),
            "receipt_digest": self.receipt_digest,
            "completed_at_ms": self.completed_at_ms,
            "execution_completed": bool(self.execution_completed),
            "effect_known": bool(self.effect_known),
            "retry_safe": bool(self.retry_safe),
            "verification_source": self.verification_source,
            "terminal_cleanup_receipt": deepcopy(dict(self.terminal_cleanup_receipt)),
            "blind_retry_allowed": bool(self.retry_safe),
            "canonical_product_service": True,
            "standard_compiler_required": True,
            "unique_runner_required": True,
            "second_runner": False,
            "brain_execution_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "automatic_retry": False,
        }


class BrainActionClosedLoopCoordinator:
    """Explicit-call BE5 coordinator over the existing canonical product service."""

    def __init__(
        self,
        kernel: BrainTaskKernel,
        bindings: Sequence[BrainActionProductBinding],
        *,
        project_root: str | Path,
        max_recent_results_per_session: int = 16,
        admission_ttl_ms: int = 30_000,
        application_run_owner: ApplicationRunOwner,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not isinstance(kernel, BrainTaskKernel):
            raise BrainActionClosedLoopError("BE5_KERNEL_TYPE_INVALID")
        if not 1 <= int(max_recent_results_per_session) <= 128:
            raise BrainActionClosedLoopError("BE5_RESULT_BUDGET_INVALID")
        if not 1_000 <= int(admission_ttl_ms) <= 5 * 60 * 1000:
            raise BrainActionClosedLoopError("BE5_ADMISSION_TTL_INVALID")
        self._kernel = kernel
        self._application_run_owner = application_run_owner
        self._root = Path(project_root).resolve()
        self._result_budget = int(max_recent_results_per_session)
        self._admission_ttl_ms = int(admission_ttl_ms)
        self._bindings: dict[str, BrainActionProductBinding] = {}
        for binding in bindings:
            if not isinstance(binding, BrainActionProductBinding):
                raise BrainActionClosedLoopError("BE5_BINDING_TYPE_INVALID")
            bid = _text(binding.binding_id, code="BE5_BINDING_ID_INVALID", limit=512)
            if bid in self._bindings:
                raise BrainActionClosedLoopError("BE5_BINDING_DUPLICATE")
            if binding.verification_kind != VERIFICATION_KIND:
                raise BrainActionClosedLoopError("BE5_VERIFICATION_KIND_UNSUPPORTED")
            path = _resolve_under(self._root, binding.project_path)
            if not path.is_file():
                raise BrainActionClosedLoopError("BE5_BINDING_PROJECT_MISSING")
            if _file_sha256(path) != binding.project_sha256:
                raise BrainActionClosedLoopError("BE5_BINDING_PROJECT_HASH_MISMATCH")
            self._bindings[bid] = binding
        self._admissions: dict[str, BrainActionLocalAdmission] = {}
        self._consumed_admissions: set[str] = set()
        self._work_admission: dict[tuple[str, str], str] = {}
        self._results: dict[str, list[BrainActionClosedLoopResult]] = {}

    @classmethod
    def create_binding(
        cls,
        *,
        binding_id: str,
        project_path: str | Path,
        project_root: str | Path,
        allowed_goal_refs: Sequence[str] = (),
    ) -> BrainActionProductBinding:
        root = Path(project_root).resolve()
        resolved = _resolve_under(root, str(project_path))
        rel = resolved.relative_to(root).as_posix()
        return BrainActionProductBinding(
            binding_id=_text(binding_id, code="BE5_BINDING_ID_INVALID", limit=512),
            project_path=rel,
            project_sha256=_file_sha256(resolved),
            allowed_goal_refs=tuple(dict.fromkeys(_text(x, code="BE5_ALLOWED_GOAL_INVALID", limit=512) for x in allowed_goal_refs)),
        )

    def _pending_action_work(self, session_id: str, work_ref: str) -> BrainTaskWorkItem:
        session = self._kernel.session(session_id)
        if session.status != "RUNNING":
            raise BrainActionClosedLoopError("BE5_SESSION_NOT_RUNNING")
        try:
            work = session.outstanding_work[work_ref]
        except KeyError as exc:
            raise BrainActionClosedLoopError("BE5_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise BrainActionClosedLoopError("BE5_WORK_NOT_PENDING")
        if work.work_kind != ACTION_WORK_KIND or work.route_owner != ACTION_ROUTE_OWNER:
            raise BrainActionClosedLoopError("BE5_WORK_NOT_ACTION_PROPOSAL")
        return work

    def admit_action(
        self,
        *,
        session_id: str,
        work_ref: str,
        binding_id: str,
        current_projection: BrainContextProjection,
        now_ms: int | None = None,
    ) -> BrainActionLocalAdmission:
        work = self._pending_action_work(session_id, work_ref)
        session = self._kernel.session(session_id)
        if not isinstance(current_projection, BrainContextProjection):
            raise BrainActionClosedLoopError("BE5_PROJECTION_TYPE_INVALID")
        if current_projection.goal_ref != session.goal_ref:
            raise BrainActionClosedLoopError("BE5_PROJECTION_GOAL_MISMATCH")
        binding = self._bindings.get(binding_id)
        if binding is None:
            raise BrainActionClosedLoopError("BE5_BINDING_NOT_FOUND")
        if binding.allowed_goal_refs and session.goal_ref not in binding.allowed_goal_refs:
            raise BrainActionClosedLoopError("BE5_BINDING_GOAL_NOT_ALLOWED")
        key = (session_id, work_ref)
        if key in self._work_admission:
            raise BrainActionClosedLoopError("BE5_WORK_ALREADY_ADMITTED")
        fresh_refs = tuple(
            item.source.ref
            for item in current_projection.selected
            if item.source.kind == "FRESH_EVIDENCE" and item.effective_freshness == "FRESH"
        )
        if not fresh_refs:
            raise BrainActionClosedLoopError("BE5_FRESH_CURRENT_EVIDENCE_REQUIRED")
        path = _resolve_under(self._root, binding.project_path)
        if _file_sha256(path) != binding.project_sha256:
            raise BrainActionClosedLoopError("BE5_BINDING_PROJECT_HASH_MISMATCH")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        body = {
            "session_id": session_id,
            "work_ref": work_ref,
            "route_ticket_id": work.route_ticket_id,
            "binding_id": binding.binding_id,
            "project_sha256": binding.project_sha256,
            "projection_digest": current_projection.projection_digest,
            "current_evidence_refs": list(fresh_refs),
            "proposal_evidence_refs": list(work.evidence_refs),
            "admitted_at_ms": now,
            "expires_at_ms": now + self._admission_ttl_ms,
        }
        admission = BrainActionLocalAdmission(
            admission_id="brain.action.admission." + _digest(body).split(":", 1)[1][:32],
            session_id=session_id,
            work_ref=work_ref,
            route_ticket_id=work.route_ticket_id,
            binding_id=binding.binding_id,
            project_path=binding.project_path,
            project_sha256=binding.project_sha256,
            projection_digest=current_projection.projection_digest,
            current_evidence_refs=fresh_refs,
            proposal_evidence_refs=tuple(work.evidence_refs),
            admitted_at_ms=now,
            expires_at_ms=now + self._admission_ttl_ms,
        )
        self._admissions[admission.admission_id] = admission
        self._work_admission[key] = admission.admission_id
        return admission

    @staticmethod
    def _semantic_verification(
        outcome: CanonicalApplicationRunOutcome,
    ) -> tuple[str, str, str, tuple[str, ...], str]:
        """Resolve verification from standard canonical Result/Receipt structures.

        No node id or exact terminal-reason string is authoritative here.  The scan
        is bounded to canonical verifier receipts and real verifier trace nodes.
        Completion booleans and generic goal states cannot establish an effect.
        """

        receipt = outcome.receipt
        topology_ok = bool(
            receipt.standard_compiler
            and receipt.unique_runner
            and not receipt.second_runner
            and receipt.identity_match
            and receipt.runner_started
        )
        if (not topology_ok or outcome.result is None
            or receipt.run_state in {"cancelled", "stopped", "timed_out"}
            or outcome.run_id != receipt.run_id
            or receipt.runner_run_id != receipt.run_id
            or getattr(outcome.result, "run_id", "") != receipt.run_id):
            return "UNVERIFIED", "", "", (), ""

        # Consume the same projection frozen by the canonical product owner.
        verification = getattr(receipt, "semantic_verification", None)
        if not isinstance(verification, Mapping) or not callable(getattr(receipt, "to_dict", None)):
            return "UNVERIFIED", "", "", (), ""
        verification = dict(verification)
        observed = canonical_result_verification(outcome.result, run_id=receipt.run_id)
        if observed[0] != verification.get("state") or observed[5] != verification.get("causal_verification"):
            return "UNVERIFIED", "", "", (), ""
        truth = terminal_receipt_truth(receipt.to_dict())
        state = truth["effect_state"] if truth["effect_state"] != "EFFECT_UNKNOWN" else "UNVERIFIED"
        return (state, str(verification.get("goal_id", "")), str(verification.get("reason", "")),
            tuple(verification.get("evidence_refs") or ()), str(verification.get("source", "")))

    def execute_admitted_action(
        self,
        admission_id: str,
        *,
        services: Any = None,
        execution_settings: Mapping[str, Any] | None = None,
        max_steps: int = 100,
        run_timeout_ms: int = 60_000,
        now_ms: int | None = None,
        execution_admission_check: Callable[[], None] | None = None,
    ) -> BrainActionClosedLoopResult:
        admission = self._admissions.get(admission_id)
        if admission is None:
            raise BrainActionClosedLoopError("BE5_ADMISSION_NOT_FOUND")
        if admission_id in self._consumed_admissions:
            raise BrainActionClosedLoopError("BE5_ADMISSION_REPLAY_REJECTED")
        execute_now = int(now_ms if now_ms is not None else time.time() * 1000)
        if execute_now > admission.expires_at_ms:
            raise BrainActionClosedLoopError("BE5_ADMISSION_EXPIRED")
        if not 1 <= int(max_steps) <= 100_000:
            raise BrainActionClosedLoopError("BE5_MAX_STEPS_INVALID")
        if not 1_000 <= int(run_timeout_ms) <= 10 * 60 * 1000:
            raise BrainActionClosedLoopError("BE5_RUN_TIMEOUT_INVALID")
        work = self._pending_action_work(admission.session_id, admission.work_ref)
        if work.route_ticket_id != admission.route_ticket_id:
            raise BrainActionClosedLoopError("BE5_ADMISSION_WORK_BINDING_MISMATCH")
        binding = self._bindings.get(admission.binding_id)
        if binding is None:
            raise BrainActionClosedLoopError("BE5_BINDING_NOT_FOUND")
        path = _resolve_under(self._root, admission.project_path)
        if _file_sha256(path) != admission.project_sha256 or admission.project_sha256 != binding.project_sha256:
            raise BrainActionClosedLoopError("BE5_BINDING_PROJECT_CHANGED_AFTER_ADMISSION")

        settings = dict(execution_settings or {})
        unsupported = set(settings) - {"real_input", "dry_run", "supervised_broad_desktop"}
        if unsupported:
            raise BrainActionClosedLoopError("BE5_APPLICATION_EXECUTION_SETTINGS_UNSUPPORTED")
        live = settings.get("real_input") is True
        if live and settings.get("dry_run") is True:
            raise BrainActionClosedLoopError("BE5_APPLICATION_EXECUTION_SETTINGS_CONFLICT")
        outcome = self._application_run_owner.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                max_steps=int(max_steps),
                run_timeout_ms=int(run_timeout_ms),
                execution_mode=APPLICATION_MODE_LIVE_AUTO if live else APPLICATION_MODE_DRY_RUN,
                operator_confirmed_real_input=live,
                emergency_stop_armed=live,
                human_takeover_priority=live,
                source_surface="resident_player2_be5",
                strategy_memory_commit_authorized=work.arguments.get("strategy_memory_commit_authorized", True) is True,
                cancellation_event=self._kernel.session(admission.session_id).cancellation_event,
                execution_admission_check=execution_admission_check,
                event_retention=128,
                skip_wait=False,
            ),
            services=services,
            detailed_view_projection=True,
        )
        verification_state, goal_id, semantic_terminal, evidence, verification_source = self._semantic_verification(outcome)
        if self._kernel.session(admission.session_id).cancellation_event.is_set():
            verification_state, goal_id, semantic_terminal, evidence, verification_source = "UNVERIFIED", "", "", (), ""
        verified = verification_state == "VERIFIED"
        explicitly_rejected = verification_state == "REJECTED"
        runner_started = bool(outcome.receipt.runner_started)
        execution_completed = bool(outcome.receipt.ok and outcome.receipt.run_state == "completed")
        if verified:
            status = RESULT_VERIFIED
            effect_known = True
            retry_safe = False
        elif explicitly_rejected:
            # A post-action observation explicitly established that the requested
            # effect was not achieved.  The effect is known, but automatic retry is
            # still forbidden because action policy belongs above BE5.
            status = RESULT_FAILED
            effect_known = True
            retry_safe = False
        elif runner_started:
            # The canonical Runner crossed the body-execution boundary, but no
            # generic verification fact proves the resulting effect.  Never blind
            # retry such a terminal attempt.
            status = RESULT_EFFECT_UNKNOWN
            effect_known = False
            retry_safe = False
        else:
            status = RESULT_FAILED
            effect_known = True
            retry_safe = True

        now = int(time.time() * 1000) if now_ms is None else max(execute_now, int(now_ms))
        receipt = outcome.receipt.to_dict()
        receipt_digest = _digest(receipt)
        body = {
            "session_id": admission.session_id,
            "work_ref": admission.work_ref,
            "admission_id": admission.admission_id,
            "binding_id": admission.binding_id,
            "run_id": outcome.receipt.run_id,
            "status": status,
            "verified": verified,
            "execution_completed": execution_completed,
            "effect_known": effect_known,
            "retry_safe": retry_safe,
            "verification_source": verification_source,
            "terminal_reason": outcome.receipt.terminal_reason,
            "error": outcome.receipt.error,
            "semantic_goal_id": goal_id,
            "semantic_terminal_reason": semantic_terminal,
            "result_evidence_refs": list(evidence),
            "receipt_digest": receipt_digest,
            "completed_at_ms": now,
        }
        result = BrainActionClosedLoopResult(
            result_id="brain.action.result." + _digest(body).split(":", 1)[1][:32],
            session_id=admission.session_id,
            work_ref=admission.work_ref,
            admission_id=admission.admission_id,
            binding_id=admission.binding_id,
            run_id=outcome.receipt.run_id,
            status=status,
            verified=verified,
            terminal_reason=outcome.receipt.terminal_reason,
            error=outcome.receipt.error,
            semantic_goal_id=goal_id,
            semantic_terminal_reason=semantic_terminal,
            result_evidence_refs=evidence,
            receipt_digest=receipt_digest,
            completed_at_ms=now,
            execution_completed=execution_completed,
            effect_known=effect_known,
            retry_safe=retry_safe,
            verification_source=verification_source,
            terminal_cleanup_receipt=deepcopy(dict(outcome.receipt.terminal_cleanup_receipt)),
            local_execution_evidence={"dispatches": deepcopy(outcome.result.goal_dispatch_results)},
        )
        with self._kernel.transition_lock:
            self._consumed_admissions.add(admission_id)
            if self._kernel.session(admission.session_id).cancellation_event.is_set():
                return result
            self._kernel.resolve_work(admission.session_id, admission.work_ref, resolution_ref=result.result_id, now_ms=now)
            bucket = self._results.setdefault(admission.session_id, [])
            bucket.append(result)
            if len(bucket) > self._result_budget:
                del bucket[: len(bucket) - self._result_budget]
        return result

    def recent_action_result_source_facts(
        self,
        session_id: str,
        *,
        now_ms: int | None = None,
    ) -> tuple[BrainContextSourceFact, ...]:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        records = tuple(self._results.get(session_id, ()))
        result: list[BrainContextSourceFact] = []
        for record in records:
            result.append(
                create_brain_context_source_fact(
                    kind="RECENT_ACTION_RESULT",
                    ref=record.result_id,
                    source_schema=BRAIN_ACTION_RESULT_SCHEMA,
                    payload=record.to_dict(),
                    summary=(
                        f"Canonical action {record.status.lower()}: {record.binding_id}; "
                        f"terminal={record.semantic_terminal_reason or record.terminal_reason}."
                    ),
                    observed_at_ms=max(1, min(record.completed_at_ms, now)),
                    expires_at_ms=record.completed_at_ms + 5 * 60 * 1000,
                    freshness=("FRESH" if now <= record.completed_at_ms + 5 * 60 * 1000 else "STALE"),
                    priority=100,
                    provenance_refs=(record.admission_id, record.run_id),
                    relevance_terms=("action", "result", record.status.lower(), record.binding_id.lower()),
                )
            )
        return tuple(result)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": BRAIN_ACTION_CLOSED_LOOP_DIAGNOSTICS_SCHEMA,
            "contract": BRAIN_ACTION_CLOSED_LOOP_CONTRACT,
            "binding_count": len(self._bindings),
            "admission_count": len(self._admissions),
            "consumed_admission_count": len(self._consumed_admissions),
            "result_count": sum(len(items) for items in self._results.values()),
            "canonical_product_service_used": True,
            "runtimeplan_wait_semantics_preserved": True,
            "fixed_goal_close_node_required": False,
            "fixed_semantic_terminal_string_required": False,
            "generic_result_receipt_verification": True,
            "effect_unknown_state_present": True,
            "blind_retry_after_unknown_effect": False,
            "standard_compiler_required": True,
            "unique_runner_required": True,
            "second_runtime_present": False,
            "provider_invocation_present": False,
            "direct_runner_import_present": False,
            "direct_input_authority": False,
            "capture_refresh_present": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "cognitive_state_write_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
            "background_scheduler_present": False,
            "automatic_retry": False,
        }


def brain_action_closed_loop_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_ACTION_CLOSED_LOOP_DIAGNOSTICS_SCHEMA,
        "contract": BRAIN_ACTION_CLOSED_LOOP_CONTRACT,
        "explicit_local_action_admission_required": True,
        "fresh_be1_grounding_required": True,
        "admission_expiry_required": True,
        "bounded_run_timeout_required": True,
        "saved_blueprint_hash_binding_required": True,
        "canonical_product_service_used": True,
        "standard_compiler_required": True,
        "unique_runner_required": True,
        "post_observation_verification_required": True,
        "runtimeplan_wait_semantics_preserved": True,
        "fixed_goal_close_node_required": False,
        "fixed_semantic_terminal_string_required": False,
        "generic_result_receipt_verification": True,
        "effect_unknown_state_present": True,
        "blind_retry_after_unknown_effect": False,
        "recent_action_result_projection_present": True,
        "second_runtime_present": False,
        "provider_execution_authority": False,
        "direct_runner_authority": False,
        "direct_input_authority": False,
        "capture_refresh_present": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "cognitive_state_write_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "network_authority": False,
        "background_scheduler_present": False,
        "automatic_retry": False,
    }


__all__ = [
    "BRAIN_ACTION_CLOSED_LOOP_CONTRACT",
    "BRAIN_ACTION_BINDING_SCHEMA",
    "BRAIN_ACTION_ADMISSION_SCHEMA",
    "BRAIN_ACTION_RESULT_SCHEMA",
    "ACTION_ROUTE_OWNER",
    "ACTION_WORK_KIND",
    "ADMISSION_STATUS",
    "RESULT_VERIFIED",
    "RESULT_FAILED",
    "VERIFICATION_KIND",
    "BrainActionClosedLoopError",
    "BrainActionProductBinding",
    "BrainActionLocalAdmission",
    "BrainActionClosedLoopResult",
    "BrainActionClosedLoopCoordinator",
    "brain_action_closed_loop_authority_facts",
]
