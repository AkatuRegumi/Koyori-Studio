from __future__ import annotations

"""EOI3 presentation-only expression arbitration.

This module owns no worker, scheduler, Runner, RuntimePlan, input backend, or
model.  It only decides whether and where an immutable ``KoyoriExpression`` may
be presented, keeps bounded process-local arbitration history, and delegates
optional cancel/interrupt/supersede controls to channels that already own their
presentation lifecycle (currently ``speech.tts``).
"""

from dataclasses import dataclass, replace
import hashlib
import time
from typing import Callable, Mapping, Sequence

from automation_studio.expression_output import (
    DESKTOP_NOTIFICATION_CHANNEL_ID,
    FRONTEND_TEXT_CHANNEL_ID,
    ExpressionChannelResult,
    ExpressionDispatcher,
    ExpressionKind,
    ExpressionLifecycleState,
    KoyoriExpression,
)

EXPRESSION_ARBITRATION_SCHEMA = "expression_arbitration_receipt_v0_1"
EXPRESSION_ARBITRATION_DIAGNOSTICS_SCHEMA = "expression_arbitration_diagnostics_v0_1"
EXPRESSION_ARBITRATION_CONTRACT = (
    "bounded_process_local_expression_priority_dedupe_supersede_cancel_interrupt_expiry_quiet_privacy_"
    "multi_channel_presentation_only_no_replay_no_runner_no_runtimeplan_no_input_no_model_no_scheduler_v0_1"
)
DEFAULT_ARBITRATION_POLICY_ID = "expression.arbitration.default.v0_1"
DEFAULT_DEDUPE_WINDOW_MS = 3000
DEFAULT_MAX_HISTORY = 128
DEFAULT_QUIET_PRIORITY_FLOOR = 80

_TERMINAL_STATES = {
    ExpressionLifecycleState.COMPLETED,
    ExpressionLifecycleState.CANCELLED,
    ExpressionLifecycleState.INTERRUPTED,
    ExpressionLifecycleState.EXPIRED,
    ExpressionLifecycleState.SUPERSEDED,
    ExpressionLifecycleState.FAILED,
}
_PENDING_STATES = {
    ExpressionLifecycleState.QUEUED,
    ExpressionLifecycleState.PRESENTING,
}


@dataclass(frozen=True)
class ExpressionArbitrationPolicyProfile:
    policy_id: str = DEFAULT_ARBITRATION_POLICY_ID
    quiet_mode: bool = False
    quiet_priority_floor: int = DEFAULT_QUIET_PRIORITY_FLOOR
    intrusive_channels: tuple[str, ...] = (DESKTOP_NOTIFICATION_CHANNEL_ID, "speech.tts")
    strict_privacy_values: tuple[str, ...] = ("private", "sensitive", "secret")
    strict_privacy_channels: tuple[str, ...] = (FRONTEND_TEXT_CHANNEL_ID,)
    dedupe_window_ms: int = DEFAULT_DEDUPE_WINDOW_MS
    dedupe_kinds: tuple[ExpressionKind, ...] = (
        ExpressionKind.NOTIFICATION,
        ExpressionKind.WARNING,
        ExpressionKind.PROGRESS,
        ExpressionKind.AMBIENT,
    )
    supersede_kinds: tuple[ExpressionKind, ...] = (
        ExpressionKind.PROGRESS,
        ExpressionKind.AMBIENT,
    )
    interrupt_lower_priority: bool = True

    def __post_init__(self) -> None:
        if not str(self.policy_id).strip():
            raise ValueError("policy_id must be non-empty")
        if not 0 <= int(self.quiet_priority_floor) <= 100:
            raise ValueError("quiet_priority_floor must be in [0, 100]")
        if int(self.dedupe_window_ms) < 0:
            raise ValueError("dedupe_window_ms must be >= 0")

    def route_channels(
        self,
        expression: KoyoriExpression,
        base_channels: Sequence[str],
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Return selected, quiet-suppressed, privacy-suppressed channels.

        Routing is filter-only.  A policy never invents a fallback channel, so
        privacy/quiet filtering cannot silently redirect presentation.
        """

        selected = [str(item).strip() for item in base_channels if str(item).strip()]
        privacy_suppressed: list[str] = []
        quiet_suppressed: list[str] = []

        if str(expression.privacy).strip().lower() in {item.lower() for item in self.strict_privacy_values}:
            allowed = set(self.strict_privacy_channels)
            keep: list[str] = []
            for channel_id in selected:
                if channel_id in allowed:
                    keep.append(channel_id)
                else:
                    privacy_suppressed.append(channel_id)
            selected = keep

        if self.quiet_mode and expression.priority < self.quiet_priority_floor:
            intrusive = set(self.intrusive_channels)
            keep = []
            for channel_id in selected:
                if channel_id in intrusive:
                    quiet_suppressed.append(channel_id)
                else:
                    keep.append(channel_id)
            selected = keep

        ordered: list[str] = []
        seen: set[str] = set()
        for channel_id in selected:
            if channel_id not in seen:
                ordered.append(channel_id)
                seen.add(channel_id)
        return tuple(ordered), tuple(quiet_suppressed), tuple(privacy_suppressed)


@dataclass(frozen=True)
class ExpressionArbitrationReceipt:
    expression_id: str
    policy_id: str
    decision: str
    state: ExpressionLifecycleState
    terminal_reason: str
    base_channels: tuple[str, ...]
    selected_channels: tuple[str, ...]
    quiet_suppressed_channels: tuple[str, ...]
    privacy_suppressed_channels: tuple[str, ...]
    channel_results: tuple[ExpressionChannelResult, ...]
    dedupe_of: str = ""
    superseded_expression_ids: tuple[str, ...] = ()
    interrupted_expression_ids: tuple[str, ...] = ()
    emitted_at_ms: int = 0
    schema: str = EXPRESSION_ARBITRATION_SCHEMA
    contract: str = EXPRESSION_ARBITRATION_CONTRACT

    @property
    def terminal(self) -> bool:
        return self.state in _TERMINAL_STATES

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "expression_id": self.expression_id,
            "policy_id": self.policy_id,
            "decision": self.decision,
            "state": self.state.value,
            "terminal_reason": self.terminal_reason,
            "base_channels": list(self.base_channels),
            "selected_channels": list(self.selected_channels),
            "quiet_suppressed_channels": list(self.quiet_suppressed_channels),
            "privacy_suppressed_channels": list(self.privacy_suppressed_channels),
            "channel_results": [item.to_dict() for item in self.channel_results],
            "dedupe_of": self.dedupe_of,
            "superseded_expression_ids": list(self.superseded_expression_ids),
            "interrupted_expression_ids": list(self.interrupted_expression_ids),
            "emitted_at_ms": self.emitted_at_ms,
            "terminal": self.terminal,
            "history_durable": False,
            "restart_replay_enabled": False,
            "scheduler_enabled": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


@dataclass
class _ArbitrationEntry:
    expression: KoyoriExpression
    signature: str
    receipt: ExpressionArbitrationReceipt


class ExpressionArbitrator:
    """Bounded, synchronous policy/arbitration layer over presentation channels."""

    def __init__(
        self,
        dispatcher: ExpressionDispatcher,
        *,
        policy: ExpressionArbitrationPolicyProfile | None = None,
        max_history: int = DEFAULT_MAX_HISTORY,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        if int(max_history) < 1:
            raise ValueError("max_history must be >= 1")
        self.dispatcher = dispatcher
        self.policy = policy or ExpressionArbitrationPolicyProfile()
        self.max_history = int(max_history)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._entries: dict[str, _ArbitrationEntry] = {}
        self._order: list[str] = []
        self._closed = False

    def set_policy(self, policy: ExpressionArbitrationPolicyProfile) -> None:
        self.policy = policy

    @staticmethod
    def _signature(expression: KoyoriExpression) -> str:
        normalized = " ".join(str(expression.text).split()).casefold()
        raw = "\n".join((expression.kind.value, expression.audience, expression.privacy, normalized))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _remember(self, expression: KoyoriExpression, receipt: ExpressionArbitrationReceipt) -> None:
        if expression.expression_id not in self._entries:
            self._order.append(expression.expression_id)
        self._entries[expression.expression_id] = _ArbitrationEntry(
            expression=expression,
            signature=self._signature(expression),
            receipt=receipt,
        )
        while len(self._order) > self.max_history:
            oldest = self._order.pop(0)
            self._entries.pop(oldest, None)

    def _recent_duplicate(self, expression: KoyoriExpression, now: int) -> str:
        if expression.kind not in self.policy.dedupe_kinds or self.policy.dedupe_window_ms <= 0:
            return ""
        signature = self._signature(expression)
        for expression_id in reversed(self._order):
            entry = self._entries.get(expression_id)
            if entry is None or entry.signature != signature:
                continue
            age = now - int(entry.receipt.emitted_at_ms)
            if age < 0 or age > self.policy.dedupe_window_ms:
                continue
            if entry.receipt.state is ExpressionLifecycleState.FAILED:
                continue
            return expression_id
        return ""

    def _pending_entries(self) -> list[_ArbitrationEntry]:
        return [
            self._entries[item]
            for item in self._order
            if item in self._entries and self._entries[item].receipt.state in _PENDING_STATES
        ]

    @staticmethod
    def _aggregate_channel_state(results: Sequence[ExpressionChannelResult]) -> tuple[ExpressionLifecycleState, str]:
        if not results:
            return ExpressionLifecycleState.CANCELLED, "presentation_suppressed_by_policy"
        states = [item.state for item in results]
        if ExpressionLifecycleState.PRESENTING in states:
            return ExpressionLifecycleState.PRESENTING, "presentation_in_progress"
        if ExpressionLifecycleState.QUEUED in states:
            return ExpressionLifecycleState.QUEUED, "presentation_queued"
        if any(item.presented for item in results):
            failures = any(item.state is ExpressionLifecycleState.FAILED for item in results)
            return ExpressionLifecycleState.COMPLETED, "presented_with_channel_failure" if failures else "presented"
        if all(item.state is ExpressionLifecycleState.EXPIRED for item in results):
            return ExpressionLifecycleState.EXPIRED, "all_selected_channels_expired"
        return ExpressionLifecycleState.FAILED, "no_selected_channel_presented"

    def _control_pending(
        self,
        entry: _ArbitrationEntry,
        *,
        operation: str,
        other_expression_id: str = "",
        reason: str = "",
    ) -> tuple[ExpressionChannelResult, ...]:
        results: list[ExpressionChannelResult] = []
        for prior in entry.receipt.channel_results:
            if prior.state not in _PENDING_STATES:
                continue
            channel = self.dispatcher.channel(prior.channel_id)
            if channel is None:
                continue
            method = getattr(channel, operation, None)
            if not callable(method):
                continue
            try:
                if operation == "cancel":
                    result = method(entry.expression.expression_id, reason=reason or "expression_cancelled")
                elif operation == "interrupt":
                    result = method(entry.expression.expression_id, interrupted_by=other_expression_id)
                elif operation == "supersede":
                    result = method(entry.expression.expression_id, superseded_by=other_expression_id)
                else:
                    continue
            except Exception as exc:
                now = int(self._now_ms())
                result = ExpressionChannelResult(
                    channel_id=prior.channel_id,
                    state=ExpressionLifecycleState.FAILED,
                    presented=False,
                    detail=f"{operation}_failed:{type(exc).__name__}: {exc}",
                    started_at_ms=now,
                    finished_at_ms=now,
                    queue_enabled=prior.queue_enabled,
                    asynchronous=prior.asynchronous,
                    provider_id=prior.provider_id,
                )
            if isinstance(result, ExpressionChannelResult):
                expected_state = {
                    "cancel": ExpressionLifecycleState.CANCELLED,
                    "interrupt": ExpressionLifecycleState.INTERRUPTED,
                    "supersede": ExpressionLifecycleState.SUPERSEDED,
                }.get(operation)
                if expected_state is None or result.state is expected_state:
                    results.append(result)
        return tuple(results)

    def _mark_prior_terminal(
        self,
        entry: _ArbitrationEntry,
        *,
        state: ExpressionLifecycleState,
        reason: str,
    ) -> None:
        entry.receipt = replace(
            entry.receipt,
            state=state,
            terminal_reason=reason,
            emitted_at_ms=int(self._now_ms()),
        )

    def submit(self, expression: KoyoriExpression) -> ExpressionArbitrationReceipt:
        now = int(self._now_ms())
        base_channels = self.dispatcher.policy.select_channels(expression)
        selected, quiet_suppressed, privacy_suppressed = self.policy.route_channels(expression, base_channels)

        if self._closed:
            receipt = ExpressionArbitrationReceipt(
                expression_id=expression.expression_id,
                policy_id=self.policy.policy_id,
                decision="REFUSED_CLOSED",
                state=ExpressionLifecycleState.FAILED,
                terminal_reason="expression_arbitrator_closed",
                base_channels=base_channels,
                selected_channels=(),
                quiet_suppressed_channels=quiet_suppressed,
                privacy_suppressed_channels=privacy_suppressed,
                channel_results=(),
                emitted_at_ms=now,
            )
            self._remember(expression, receipt)
            return receipt

        if expression.expires_at_ms and now >= expression.expires_at_ms:
            receipt = ExpressionArbitrationReceipt(
                expression_id=expression.expression_id,
                policy_id=self.policy.policy_id,
                decision="EXPIRED",
                state=ExpressionLifecycleState.EXPIRED,
                terminal_reason="expression_expired_before_arbitration",
                base_channels=base_channels,
                selected_channels=selected,
                quiet_suppressed_channels=quiet_suppressed,
                privacy_suppressed_channels=privacy_suppressed,
                channel_results=(),
                emitted_at_ms=now,
            )
            self._remember(expression, receipt)
            return receipt

        duplicate_of = self._recent_duplicate(expression, now)
        if duplicate_of:
            receipt = ExpressionArbitrationReceipt(
                expression_id=expression.expression_id,
                policy_id=self.policy.policy_id,
                decision="DEDUPED",
                state=ExpressionLifecycleState.SUPERSEDED,
                terminal_reason=f"duplicate_within_dedupe_window:{duplicate_of}",
                base_channels=base_channels,
                selected_channels=(),
                quiet_suppressed_channels=quiet_suppressed,
                privacy_suppressed_channels=privacy_suppressed,
                channel_results=(),
                dedupe_of=duplicate_of,
                emitted_at_ms=now,
            )
            self._remember(expression, receipt)
            return receipt

        # Refresh process-local pending projections before arbitration so a
        # channel that completed between submissions cannot be retroactively
        # marked interrupted/superseded.
        for prior_id in list(self._order):
            prior_entry = self._entries.get(prior_id)
            if prior_entry is not None and prior_entry.receipt.state in _PENDING_STATES:
                self.refresh(prior_id)

        superseded_ids: list[str] = []
        interrupted_ids: list[str] = []
        for prior in list(self._pending_entries()):
            if (
                expression.kind in self.policy.supersede_kinds
                and prior.expression.kind is expression.kind
                and prior.expression.audience == expression.audience
            ):
                controlled = self._control_pending(
                    prior,
                    operation="supersede",
                    other_expression_id=expression.expression_id,
                )
                if controlled:
                    self._mark_prior_terminal(
                        prior,
                        state=ExpressionLifecycleState.SUPERSEDED,
                        reason=f"superseded_by_newer_expression:{expression.expression_id}",
                    )
                    superseded_ids.append(prior.expression.expression_id)
                continue
            if (
                self.policy.interrupt_lower_priority
                and prior.expression.interruptible
                and expression.priority > prior.expression.priority
            ):
                controlled = self._control_pending(
                    prior,
                    operation="interrupt",
                    other_expression_id=expression.expression_id,
                )
                if controlled:
                    self._mark_prior_terminal(
                        prior,
                        state=ExpressionLifecycleState.INTERRUPTED,
                        reason=f"interrupted_by_higher_priority_expression:{expression.expression_id}",
                    )
                    interrupted_ids.append(prior.expression.expression_id)

        if not selected:
            reasons: list[str] = []
            if privacy_suppressed:
                reasons.append("privacy")
            if quiet_suppressed:
                reasons.append("quiet")
            terminal_reason = "presentation_suppressed_by_" + "_and_".join(reasons or ["policy"])
            receipt = ExpressionArbitrationReceipt(
                expression_id=expression.expression_id,
                policy_id=self.policy.policy_id,
                decision="SUPPRESSED",
                state=ExpressionLifecycleState.CANCELLED,
                terminal_reason=terminal_reason,
                base_channels=base_channels,
                selected_channels=(),
                quiet_suppressed_channels=quiet_suppressed,
                privacy_suppressed_channels=privacy_suppressed,
                channel_results=(),
                superseded_expression_ids=tuple(superseded_ids),
                interrupted_expression_ids=tuple(interrupted_ids),
                emitted_at_ms=now,
            )
            self._remember(expression, receipt)
            return receipt

        dispatch = self.dispatcher.dispatch(expression, selected_channels=selected)
        receipt = ExpressionArbitrationReceipt(
            expression_id=expression.expression_id,
            policy_id=self.policy.policy_id,
            decision="DISPATCHED",
            state=dispatch.state,
            terminal_reason=dispatch.terminal_reason,
            base_channels=base_channels,
            selected_channels=selected,
            quiet_suppressed_channels=quiet_suppressed,
            privacy_suppressed_channels=privacy_suppressed,
            channel_results=dispatch.channel_results,
            superseded_expression_ids=tuple(superseded_ids),
            interrupted_expression_ids=tuple(interrupted_ids),
            emitted_at_ms=int(self._now_ms()),
        )
        self._remember(expression, receipt)
        return receipt

    def refresh(self, expression_id: str) -> ExpressionArbitrationReceipt | None:
        entry = self._entries.get(str(expression_id))
        if entry is None:
            return None
        if entry.receipt.state not in _PENDING_STATES:
            return entry.receipt

        refreshed: list[ExpressionChannelResult] = []
        for prior in entry.receipt.channel_results:
            if prior.state not in _PENDING_STATES:
                refreshed.append(prior)
                continue
            channel = self.dispatcher.channel(prior.channel_id)
            method = getattr(channel, "snapshot", None) if channel is not None else None
            if not callable(method):
                refreshed.append(prior)
                continue
            current = method(entry.expression.expression_id)
            refreshed.append(current if isinstance(current, ExpressionChannelResult) else prior)
        state, reason = self._aggregate_channel_state(refreshed)
        entry.receipt = replace(
            entry.receipt,
            state=state,
            terminal_reason=reason,
            channel_results=tuple(refreshed),
            emitted_at_ms=int(self._now_ms()),
        )
        return entry.receipt

    def cancel(self, expression_id: str, *, reason: str = "expression_cancelled") -> ExpressionArbitrationReceipt | None:
        entry = self._entries.get(str(expression_id))
        if entry is None:
            return None
        if entry.receipt.state in _TERMINAL_STATES:
            return entry.receipt
        controlled = self._control_pending(entry, operation="cancel", reason=reason)
        entry.receipt = replace(
            entry.receipt,
            decision="CANCELLED",
            state=ExpressionLifecycleState.CANCELLED,
            terminal_reason=str(reason or "expression_cancelled"),
            channel_results=tuple(
                next((item for item in controlled if item.channel_id == prior.channel_id), prior)
                for prior in entry.receipt.channel_results
            ),
            emitted_at_ms=int(self._now_ms()),
        )
        return entry.receipt

    def snapshot(self, expression_id: str) -> ExpressionArbitrationReceipt | None:
        entry = self._entries.get(str(expression_id))
        return None if entry is None else entry.receipt

    def diagnostics(self) -> dict[str, object]:
        pending = [entry.expression.expression_id for entry in self._pending_entries()]
        return {
            "schema": EXPRESSION_ARBITRATION_DIAGNOSTICS_SCHEMA,
            "contract": EXPRESSION_ARBITRATION_CONTRACT,
            "policy_id": self.policy.policy_id,
            "quiet_mode": self.policy.quiet_mode,
            "quiet_priority_floor": self.policy.quiet_priority_floor,
            "history_count": len(self._entries),
            "max_history": self.max_history,
            "pending_expression_ids": pending,
            "closed": self._closed,
            "history_durable": False,
            "restart_replay_enabled": False,
            "general_scheduler_enabled": False,
            "worker_owned": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "model_authority": False,
        }

    def close(self, *, reason: str = "expression_arbitrator_closed") -> None:
        if self._closed:
            return
        for entry in list(self._pending_entries()):
            self.cancel(entry.expression.expression_id, reason=reason)
        self._closed = True


def arbitration_diagnostics(
    receipt: ExpressionArbitrationReceipt | Mapping[str, object] | None,
) -> dict[str, object]:
    if receipt is None:
        return {}
    payload = receipt.to_dict() if isinstance(receipt, ExpressionArbitrationReceipt) else dict(receipt)
    return {
        "schema": payload.get("schema", ""),
        "expression_id": payload.get("expression_id", ""),
        "decision": payload.get("decision", ""),
        "state": payload.get("state", ""),
        "terminal_reason": payload.get("terminal_reason", ""),
        "selected_channels": list(payload.get("selected_channels", []) or []),
        "quiet_suppressed_channels": list(payload.get("quiet_suppressed_channels", []) or []),
        "privacy_suppressed_channels": list(payload.get("privacy_suppressed_channels", []) or []),
        "dedupe_of": payload.get("dedupe_of", ""),
        "superseded_expression_ids": list(payload.get("superseded_expression_ids", []) or []),
        "interrupted_expression_ids": list(payload.get("interrupted_expression_ids", []) or []),
        "history_durable": False,
        "restart_replay_enabled": False,
        "scheduler_enabled": False,
        "execution_authority": False,
    }


__all__ = [
    "DEFAULT_ARBITRATION_POLICY_ID",
    "DEFAULT_DEDUPE_WINDOW_MS",
    "DEFAULT_MAX_HISTORY",
    "DEFAULT_QUIET_PRIORITY_FLOOR",
    "EXPRESSION_ARBITRATION_CONTRACT",
    "EXPRESSION_ARBITRATION_DIAGNOSTICS_SCHEMA",
    "EXPRESSION_ARBITRATION_SCHEMA",
    "ExpressionArbitrationPolicyProfile",
    "ExpressionArbitrationReceipt",
    "ExpressionArbitrator",
    "arbitration_diagnostics",
]
