from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from automation_studio.active_goal_lifecycle import ActiveGoal, GOAL_STATE_ACTIVE, normalize_active_goal

ACTIVE_GOAL_DISPATCH_OP = "active_goal_dispatch"
EXECUTOR_BINDING_SCHEMA = "executor_binding_v0_1"
ACTIVE_GOAL_DISPATCH_ENVELOPE_SCHEMA_V1 = "active_goal_dispatch_envelope_v0_1"
ACTIVE_GOAL_DISPATCH_ENVELOPE_SCHEMA = "active_goal_dispatch_envelope_v0_2"
GOAL_DISPATCH_RECEIPT_SCHEMA = "goal_dispatch_receipt_v0_1"
ACTIVE_GOAL_DISPATCH_RESULT_SCHEMA = "active_goal_dispatch_result_v0_1"
ACTIVE_GOAL_DISPATCH_CONTRACT = "runner_owned_active_goal_dispatch_envelope_and_executor_binding_v0_1"

RECEIPT_STATUS_DISPATCHED = "DISPATCHED"
RECEIPT_STATUS_SUCCEEDED = "SUCCEEDED"
RECEIPT_STATUS_FAILED = "FAILED"
RECEIPT_STATUS_CANCELLED = "CANCELLED"
RECEIPT_STATUS_TIMEOUT = "TIMEOUT"
RECEIPT_STATUS_REJECTED = "REJECTED"
RECEIPT_STATUSES = frozenset({
    RECEIPT_STATUS_DISPATCHED,
    RECEIPT_STATUS_SUCCEEDED,
    RECEIPT_STATUS_FAILED,
    RECEIPT_STATUS_CANCELLED,
    RECEIPT_STATUS_TIMEOUT,
    RECEIPT_STATUS_REJECTED,
})


@dataclass(frozen=True)
class ExecutorBinding:
    binding_id: str
    intent_kind: str
    executor_ref: str
    executor_kind: str
    task_type: str
    enabled: bool = True
    dry_run_only: bool = True
    priority: int = 0
    payload_defaults: dict[str, Any] = field(default_factory=dict)
    schema_version: str = EXECUTOR_BINDING_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ActiveGoalDispatchEnvelope:
    dispatch_id: str
    goal_id: str
    intent_id: str
    candidate_id: str
    intent_kind: str
    binding_id: str
    executor_ref: str
    executor_kind: str
    task_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    source_evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    priority: int = 0
    created_at_ms: int = 0
    expires_at_ms: int = 0
    dry_run_only: bool = True
    semantic_kind: str = ""
    target_ref: dict[str, Any] = field(default_factory=dict)
    scene_identity: dict[str, Any] = field(default_factory=dict)
    observed_at_ms: int = 0
    deadline_at_monotonic_ms: int = 0
    confidence: float = 0.0
    retention_policy: str = "persistent_until_terminal"
    arbitration_revision: str = ""
    schema_version: str = ACTIVE_GOAL_DISPATCH_ENVELOPE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["source_evidence_ids"] = list(self.source_evidence_ids)
        return payload


@dataclass(frozen=True)
class GoalDispatchReceipt:
    receipt_id: str
    dispatch_id: str
    goal_id: str
    intent_id: str
    binding_id: str
    executor_ref: str
    status: str
    detail: str = ""
    started_at_ms: int = 0
    finished_at_ms: int = 0
    real_input: bool = False
    controller_started: bool = False
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = GOAL_DISPATCH_RECEIPT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ActiveGoalDispatchResult:
    ok: bool
    outcome: str
    dispatch_envelope: ActiveGoalDispatchEnvelope | None = None
    dispatch_receipt: GoalDispatchReceipt | None = None
    goal_result_feedback: dict[str, Any] | None = None
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = ACTIVE_GOAL_DISPATCH_RESULT_SCHEMA
    contract: str = ACTIVE_GOAL_DISPATCH_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "outcome": str(self.outcome),
            "dispatch_envelope": self.dispatch_envelope.to_dict() if self.dispatch_envelope else None,
            "dispatch_receipt": self.dispatch_receipt.to_dict() if self.dispatch_receipt else None,
            "goal_result_feedback": dict(self.goal_result_feedback) if self.goal_result_feedback else None,
            "detail": str(self.detail),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": bool(self.dispatch_receipt.real_input) if self.dispatch_receipt else False,
            "controller_started": bool(self.dispatch_receipt.controller_started) if self.dispatch_receipt else False,
        }


def normalize_executor_binding(value: Any) -> ExecutorBinding:
    if isinstance(value, ExecutorBinding):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"executor binding must be dict or ExecutorBinding, got {type(value).__name__}")
    binding_id = str(value.get("binding_id", "") or "").strip()
    intent_kind = str(value.get("intent_kind", "") or "").strip()
    executor_ref = str(value.get("executor_ref", value.get("executor_id", "")) or "").strip()
    executor_kind = str(value.get("executor_kind", "") or "").strip()
    task_type = str(value.get("task_type", "") or "").strip()
    if not all((binding_id, intent_kind, executor_ref, executor_kind, task_type)):
        raise ValueError("executor binding requires binding_id, intent_kind, executor_ref, executor_kind and task_type")
    return ExecutorBinding(
        binding_id=binding_id,
        intent_kind=intent_kind,
        executor_ref=executor_ref,
        executor_kind=executor_kind,
        task_type=task_type,
        enabled=bool(value.get("enabled", True)),
        dry_run_only=bool(value.get("dry_run_only", True)),
        priority=int(value.get("priority", 0) or 0),
        payload_defaults=dict(value.get("payload_defaults", {}) or {}),
        schema_version=str(value.get("schema_version", EXECUTOR_BINDING_SCHEMA) or EXECUTOR_BINDING_SCHEMA),
    )


def normalize_goal_dispatch_receipt(value: Any) -> GoalDispatchReceipt:
    if isinstance(value, GoalDispatchReceipt):
        receipt = value
    elif isinstance(value, dict):
        status = str(value.get("status", "") or "").strip().upper()
        if status not in RECEIPT_STATUSES:
            raise ValueError(f"unsupported dispatch receipt status: {status or '<empty>'}")
        receipt = GoalDispatchReceipt(
            receipt_id=str(value.get("receipt_id", "") or "").strip(),
            dispatch_id=str(value.get("dispatch_id", "") or "").strip(),
            goal_id=str(value.get("goal_id", "") or "").strip(),
            intent_id=str(value.get("intent_id", "") or "").strip(),
            binding_id=str(value.get("binding_id", "") or "").strip(),
            executor_ref=str(value.get("executor_ref", value.get("executor_id", "")) or "").strip(),
            status=status,
            detail=str(value.get("detail", "") or ""),
            started_at_ms=int(value.get("started_at_ms", 0) or 0),
            finished_at_ms=int(value.get("finished_at_ms", 0) or 0),
            real_input=bool(value.get("real_input", False)),
            controller_started=bool(value.get("controller_started", False)),
            payload=dict(value.get("payload", {}) or {}),
            schema_version=str(value.get("schema_version", GOAL_DISPATCH_RECEIPT_SCHEMA) or GOAL_DISPATCH_RECEIPT_SCHEMA),
        )
    else:
        raise TypeError(f"dispatch receipt must be dict or GoalDispatchReceipt, got {type(value).__name__}")
    if not all((receipt.receipt_id, receipt.dispatch_id, receipt.goal_id, receipt.intent_id, receipt.binding_id, receipt.executor_ref)):
        raise ValueError("dispatch receipt requires receipt_id, dispatch_id, goal_id, intent_id, binding_id and executor_ref")
    return receipt


def resolve_active_goal_dispatch(
    active_goal: Any,
    *,
    bindings: Any,
    now_ms: int = 0,
    ttl_ms: int = 1000,
) -> ActiveGoalDispatchResult:
    """Resolve one ACTIVE goal to exactly one explicit executor binding.

    This function only creates a dispatch envelope. It never invokes an
    executor, starts a Controller, or touches input services.
    """
    goal = normalize_active_goal(active_goal)
    if goal is None:
        return ActiveGoalDispatchResult(ok=True, outcome="no_goal", detail="no active goal to bind")
    if goal.state != GOAL_STATE_ACTIVE:
        return ActiveGoalDispatchResult(
            ok=True,
            outcome="terminal_goal",
            detail=f"goal state {goal.state} is not dispatchable",
            diagnostics={"goal_state": goal.state, "goal_id": goal.goal_id},
        )
    raw_bindings = bindings or []
    if isinstance(raw_bindings, dict):
        raw_bindings = raw_bindings.get("bindings", raw_bindings.get("executor_bindings", []))
    if not isinstance(raw_bindings, (list, tuple)):
        return ActiveGoalDispatchResult(ok=False, outcome="failure", detail="executor bindings must be a list")
    try:
        normalized = [normalize_executor_binding(item) for item in raw_bindings]
    except (TypeError, ValueError) as exc:
        return ActiveGoalDispatchResult(ok=False, outcome="failure", detail=f"invalid executor binding: {exc}")
    matches = [item for item in normalized if item.enabled and item.intent_kind == goal.intent_kind]
    if not matches:
        return ActiveGoalDispatchResult(
            ok=True,
            outcome="unbound",
            detail=f"no enabled executor binding for intent_kind={goal.intent_kind}",
            diagnostics={"intent_kind": goal.intent_kind, "binding_count": len(normalized)},
        )
    matches.sort(key=lambda item: (-item.priority, item.binding_id, item.executor_ref))
    highest_priority = matches[0].priority
    top = [item for item in matches if item.priority == highest_priority]
    if len(top) != 1:
        return ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            detail=f"ambiguous executor bindings for intent_kind={goal.intent_kind} priority={highest_priority}",
            diagnostics={"binding_ids": [item.binding_id for item in top]},
        )
    binding = top[0]
    payload = dict(binding.payload_defaults)
    payload.update(dict(goal.payload))
    envelope = ActiveGoalDispatchEnvelope(
        dispatch_id=f"dispatch:{goal.goal_id}:{binding.binding_id}:{int(now_ms)}",
        goal_id=goal.goal_id,
        intent_id=goal.intent_id,
        candidate_id=goal.candidate_id,
        intent_kind=goal.intent_kind,
        binding_id=binding.binding_id,
        executor_ref=binding.executor_ref,
        executor_kind=binding.executor_kind,
        task_type=binding.task_type,
        payload=payload,
        source_evidence_ids=tuple(goal.source_evidence_ids),
        priority=goal.priority,
        created_at_ms=int(now_ms),
        expires_at_ms=int(now_ms) + max(1, int(ttl_ms)),
        dry_run_only=bool(binding.dry_run_only),
        semantic_kind=goal.semantic_kind,
        target_ref=dict(goal.target_ref),
        scene_identity=dict(goal.scene_identity),
        observed_at_ms=goal.observed_at_ms,
        deadline_at_monotonic_ms=goal.deadline_at_monotonic_ms,
        confidence=goal.confidence,
        retention_policy=goal.retention_policy,
        arbitration_revision=goal.arbitration_revision,
    )
    return ActiveGoalDispatchResult(
        ok=True,
        outcome="bound",
        dispatch_envelope=envelope,
        detail=f"bound {goal.intent_kind} to {binding.executor_ref}",
        diagnostics={"binding_id": binding.binding_id, "executor_kind": binding.executor_kind},
    )



def controller_task_node_from_dispatch_envelope(
    envelope: ActiveGoalDispatchEnvelope,
    *,
    node_id: str | None = None,
    source_node: str = "",
) -> Any:
    """Materialize one explicit ControllerTask node from a dispatch envelope.

    This is a structural bridge only.  It does not run a Controller and it does
    not select an implementation outside the envelope's explicit binding.
    """
    from automation_studio.runtime_plan.controller_task import CONTROLLER_TASK_OP
    from automation_studio.runtime_plan.models import RuntimeNode

    if envelope.task_type != "controller":
        raise ValueError(f"dispatch envelope task_type must be controller, got {envelope.task_type}")
    if envelope.executor_kind != "stateful_controller":
        raise ValueError(
            f"dispatch envelope executor_kind must be stateful_controller, got {envelope.executor_kind}"
        )
    params = dict(envelope.payload or {})
    params.setdefault("controller_kind", envelope.intent_kind)
    params.setdefault("controller_id", f"controller:{envelope.dispatch_id}")
    params["active_goal_id"] = envelope.goal_id
    params["active_intent_id"] = envelope.intent_id
    params["dispatch_id"] = envelope.dispatch_id
    params["executor_binding_id"] = envelope.binding_id
    params["semantic_kind"] = envelope.semantic_kind
    params["target_ref"] = dict(envelope.target_ref)
    params["scene_identity"] = dict(envelope.scene_identity)
    params["observed_at_ms"] = int(envelope.observed_at_ms)
    params["deadline_at_monotonic_ms"] = int(envelope.deadline_at_monotonic_ms)
    params["confidence"] = float(envelope.confidence)
    params["retention_policy"] = envelope.retention_policy
    params["arbitration_revision"] = envelope.arbitration_revision
    return RuntimeNode(
        id=node_id or f"controller_task:{envelope.dispatch_id}",
        op=CONTROLLER_TASK_OP,
        task_type="controller",
        spec=envelope.executor_ref,
        params=params,
        source_node=source_node,
    )


def goal_dispatch_receipt_from_controller_task_result(
    envelope: ActiveGoalDispatchEnvelope,
    task_result: Any,
    *,
    finished_at_ms: int = 0,
) -> GoalDispatchReceipt:
    """Convert an existing ControllerTask terminal result into one goal receipt."""
    from automation_studio.runtime_plan.controller_task import normalize_controller_task_result

    task = normalize_controller_task_result(task_result)
    outcome = str(task.outcome or "failure").lower()
    if task.ok:
        status = RECEIPT_STATUS_SUCCEEDED
    elif outcome == "cancelled":
        status = RECEIPT_STATUS_CANCELLED
    elif outcome == "timeout":
        status = RECEIPT_STATUS_TIMEOUT
    elif outcome == "rejected":
        status = RECEIPT_STATUS_REJECTED
    else:
        status = RECEIPT_STATUS_FAILED
    controller_result = dict(task.controller_result or {})
    diagnostics = dict(task.diagnostics or {})
    input_clean = controller_result.get("input_clean", diagnostics.get("input_clean"))
    if input_clean is False:
        status = RECEIPT_STATUS_FAILED
    return GoalDispatchReceipt(
        receipt_id=f"receipt:{envelope.dispatch_id}:controller_task",
        dispatch_id=envelope.dispatch_id,
        goal_id=envelope.goal_id,
        intent_id=envelope.intent_id,
        binding_id=envelope.binding_id,
        executor_ref=envelope.executor_ref,
        status=status,
        detail=str(task.detail or outcome),
        started_at_ms=int(envelope.created_at_ms),
        finished_at_ms=max(int(envelope.created_at_ms), int(finished_at_ms or envelope.created_at_ms)),
        real_input=bool(controller_result.get("real_input", False)),
        controller_started=True,
        payload={
            "controller_task_result": task.to_dict(),
            "controller_result": controller_result,
            "input_clean": input_clean,
        },
    )

def goal_result_feedback_from_dispatch_receipt(receipt: GoalDispatchReceipt) -> dict[str, Any] | None:
    status_map = {
        RECEIPT_STATUS_SUCCEEDED: "success",
        RECEIPT_STATUS_FAILED: "failed",
        RECEIPT_STATUS_CANCELLED: "cancelled",
        RECEIPT_STATUS_TIMEOUT: "timeout",
    }
    status = status_map.get(receipt.status)
    if status is None:
        return None
    return {
        "feedback_id": f"feedback:{receipt.receipt_id}",
        "status": status,
        "goal_id": receipt.goal_id,
        "intent_id": receipt.intent_id,
        "reason": receipt.detail or receipt.status.lower(),
        "receipt_id": receipt.receipt_id,
        "observed_at_ms": receipt.finished_at_ms,
        "payload": dict(receipt.payload),
    }
