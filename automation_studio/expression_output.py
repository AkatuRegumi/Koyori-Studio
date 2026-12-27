from __future__ import annotations

"""Human-facing Koyori expression contracts and synchronous presentation channels.

EOI1 deliberately keeps this layer presentation-only.  It does not own a
Runner, RuntimePlan, input backend, model, scheduler, or durable work queue.
Cognition produces one :class:`KoyoriExpression`; policy selects presentation
channels; adapters present that same semantic object and return bounded
receipts/diagnostics.
"""

from dataclasses import dataclass
from enum import Enum
import time
import uuid
from typing import Callable, Mapping, Protocol, Sequence

KOYORI_EXPRESSION_SCHEMA = "koyori_expression_v0_1"
EXPRESSION_CHANNEL_SCHEMA = "expression_channel_v0_1"
EXPRESSION_DISPATCH_RECEIPT_SCHEMA = "expression_dispatch_receipt_v0_1"
EXPRESSION_OUTPUT_CONTRACT = (
    "cognition_to_single_koyori_expression_to_policy_selected_presentation_channels_"
    "channel_managed_lifecycle_allowed_no_runner_no_runtimeplan_no_input_no_model_authority_v0_2"
)
DEFAULT_EXPRESSION_POLICY_ID = "expression.policy.default.v0_1"
FRONTEND_TEXT_CHANNEL_ID = "frontend.text"
DESKTOP_NOTIFICATION_CHANNEL_ID = "desktop.notification"


class ExpressionKind(str, Enum):
    REPLY = "reply"
    NOTIFICATION = "notification"
    WARNING = "warning"
    PROGRESS = "progress"
    QUESTION = "question"
    AMBIENT = "ambient"


class ExpressionLifecycleState(str, Enum):
    QUEUED = "QUEUED"
    PRESENTING = "PRESENTING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"
    EXPIRED = "EXPIRED"
    SUPERSEDED = "SUPERSEDED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class KoyoriExpression:
    expression_id: str
    kind: ExpressionKind
    text: str
    priority: int = 20
    urgency: str = "normal"
    interruptible: bool = True
    expires_at_ms: int = 0
    audience: str = "user"
    privacy: str = "local"
    preferred_channels: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    acknowledgement_policy: str = "none"
    schema: str = KOYORI_EXPRESSION_SCHEMA
    contract: str = EXPRESSION_OUTPUT_CONTRACT

    def __post_init__(self) -> None:
        if not str(self.expression_id).strip():
            raise ValueError("expression_id must be non-empty")
        if not str(self.text).strip():
            raise ValueError("expression text must be non-empty")
        if not 0 <= int(self.priority) <= 100:
            raise ValueError("expression priority must be in [0, 100]")
        if int(self.expires_at_ms) < 0:
            raise ValueError("expires_at_ms must be >= 0")

    @classmethod
    def create(
        cls,
        *,
        kind: ExpressionKind | str,
        text: str,
        priority: int = 20,
        urgency: str = "normal",
        interruptible: bool = True,
        expires_at_ms: int = 0,
        audience: str = "user",
        privacy: str = "local",
        preferred_channels: Sequence[str] = (),
        source_refs: Sequence[str] = (),
        acknowledgement_policy: str = "none",
        expression_id: str = "",
    ) -> "KoyoriExpression":
        return cls(
            expression_id=str(expression_id or f"expression.{uuid.uuid4().hex}"),
            kind=kind if isinstance(kind, ExpressionKind) else ExpressionKind(str(kind)),
            text=str(text),
            priority=int(priority),
            urgency=str(urgency or "normal"),
            interruptible=bool(interruptible),
            expires_at_ms=int(expires_at_ms),
            audience=str(audience or "user"),
            privacy=str(privacy or "local"),
            preferred_channels=tuple(str(item) for item in preferred_channels if str(item)),
            source_refs=tuple(str(item) for item in source_refs if str(item)),
            acknowledgement_policy=str(acknowledgement_policy or "none"),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "expression_id": self.expression_id,
            "kind": self.kind.value,
            "text": self.text,
            "priority": self.priority,
            "urgency": self.urgency,
            "interruptible": self.interruptible,
            "expires_at_ms": self.expires_at_ms,
            "audience": self.audience,
            "privacy": self.privacy,
            "preferred_channels": list(self.preferred_channels),
            "source_refs": list(self.source_refs),
            "acknowledgement_policy": self.acknowledgement_policy,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


@dataclass(frozen=True)
class ExpressionChannelResult:
    channel_id: str
    state: ExpressionLifecycleState
    presented: bool
    detail: str = ""
    started_at_ms: int = 0
    finished_at_ms: int = 0
    queue_enabled: bool = False
    asynchronous: bool = False
    provider_id: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": EXPRESSION_CHANNEL_SCHEMA,
            "channel_id": self.channel_id,
            "state": self.state.value,
            "presented": self.presented,
            "detail": self.detail,
            "started_at_ms": self.started_at_ms,
            "finished_at_ms": self.finished_at_ms,
            "queue_enabled": self.queue_enabled,
            "asynchronous": self.asynchronous,
            "provider_id": self.provider_id,
        }


@dataclass(frozen=True)
class ExpressionDispatchReceipt:
    expression_id: str
    policy_id: str
    state: ExpressionLifecycleState
    terminal_reason: str
    selected_channels: tuple[str, ...]
    channel_results: tuple[ExpressionChannelResult, ...]
    emitted_at_ms: int
    schema: str = EXPRESSION_DISPATCH_RECEIPT_SCHEMA
    contract: str = EXPRESSION_OUTPUT_CONTRACT

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "expression_id": self.expression_id,
            "policy_id": self.policy_id,
            "state": self.state.value,
            "terminal_reason": self.terminal_reason,
            "selected_channels": list(self.selected_channels),
            "channel_results": [item.to_dict() for item in self.channel_results],
            "emitted_at_ms": self.emitted_at_ms,
            "queue_enabled": any(item.queue_enabled for item in self.channel_results),
            "scheduler_enabled": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


@dataclass(frozen=True)
class ExpressionPolicyProfile:
    policy_id: str = DEFAULT_EXPRESSION_POLICY_ID
    default_reply_channels: tuple[str, ...] = (FRONTEND_TEXT_CHANNEL_ID,)
    default_notification_channels: tuple[str, ...] = (DESKTOP_NOTIFICATION_CHANNEL_ID,)
    default_warning_channels: tuple[str, ...] = (
        FRONTEND_TEXT_CHANNEL_ID,
        DESKTOP_NOTIFICATION_CHANNEL_ID,
    )
    default_progress_channels: tuple[str, ...] = (FRONTEND_TEXT_CHANNEL_ID,)
    default_question_channels: tuple[str, ...] = (FRONTEND_TEXT_CHANNEL_ID,)
    default_ambient_channels: tuple[str, ...] = (FRONTEND_TEXT_CHANNEL_ID,)

    def select_channels(self, expression: KoyoriExpression) -> tuple[str, ...]:
        if expression.preferred_channels:
            raw = expression.preferred_channels
        else:
            raw = {
                ExpressionKind.REPLY: self.default_reply_channels,
                ExpressionKind.NOTIFICATION: self.default_notification_channels,
                ExpressionKind.WARNING: self.default_warning_channels,
                ExpressionKind.PROGRESS: self.default_progress_channels,
                ExpressionKind.QUESTION: self.default_question_channels,
                ExpressionKind.AMBIENT: self.default_ambient_channels,
            }[expression.kind]
        ordered: list[str] = []
        seen: set[str] = set()
        for value in raw:
            channel_id = str(value).strip()
            if channel_id and channel_id not in seen:
                ordered.append(channel_id)
                seen.add(channel_id)
        return tuple(ordered)


class ExpressionChannel(Protocol):
    channel_id: str

    def present(self, expression: KoyoriExpression) -> ExpressionChannelResult:
        ...


ExpressionPresenter = Callable[[KoyoriExpression], object]


class CallbackExpressionChannel:
    """Small adapter around an existing presentation callback.

    The callback receives the full immutable expression so every UI surface sees
    the same semantic truth.  Any callback exception is captured in the channel
    receipt and never creates an execution fallback.
    """

    def __init__(self, channel_id: str, presenter: ExpressionPresenter) -> None:
        channel_id = str(channel_id).strip()
        if not channel_id:
            raise ValueError("channel_id must be non-empty")
        self.channel_id = channel_id
        self._presenter = presenter

    def present(self, expression: KoyoriExpression) -> ExpressionChannelResult:
        started = int(time.time() * 1000)
        try:
            result = self._presenter(expression)
        except Exception as exc:  # presentation failure is diagnostic-only
            finished = int(time.time() * 1000)
            return ExpressionChannelResult(
                channel_id=self.channel_id,
                state=ExpressionLifecycleState.FAILED,
                presented=False,
                detail=f"{type(exc).__name__}: {exc}",
                started_at_ms=started,
                finished_at_ms=finished,
            )
        finished = int(time.time() * 1000)
        detail = "" if result is None else str(result)
        return ExpressionChannelResult(
            channel_id=self.channel_id,
            state=ExpressionLifecycleState.COMPLETED,
            presented=True,
            detail=detail,
            started_at_ms=started,
            finished_at_ms=finished,
        )


class FrontendTextExpressionChannel(CallbackExpressionChannel):
    def __init__(self, presenter: ExpressionPresenter) -> None:
        super().__init__(FRONTEND_TEXT_CHANNEL_ID, presenter)


class DesktopNotificationExpressionChannel(CallbackExpressionChannel):
    def __init__(self, presenter: ExpressionPresenter) -> None:
        super().__init__(DESKTOP_NOTIFICATION_CHANNEL_ID, presenter)


class ExpressionDispatcher:
    """Synchronous, presentation-only expression dispatcher.

    EOI1 intentionally has no queue, worker, scheduler, retry, fallback, or
    execution authority.  Future lifecycle work can sit on this contract without
    letting presentation become a second runtime.
    """

    def __init__(
        self,
        *,
        policy: ExpressionPolicyProfile | None = None,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self.policy = policy or ExpressionPolicyProfile()
        self._channels: dict[str, ExpressionChannel] = {}
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))

    def register_channel(self, channel: ExpressionChannel) -> None:
        channel_id = str(channel.channel_id).strip()
        if not channel_id:
            raise ValueError("channel_id must be non-empty")
        self._channels[channel_id] = channel

    def unregister_channel(self, channel_id: str) -> None:
        self._channels.pop(str(channel_id), None)

    def registered_channel_ids(self) -> tuple[str, ...]:
        return tuple(self._channels)

    def channel(self, channel_id: str) -> ExpressionChannel | None:
        """Return a registered presentation adapter without transferring authority.

        EOI3 arbitration uses this only for optional presentation lifecycle
        controls such as speech cancel/supersede/interrupt.  The dispatcher
        remains presentation-only and owns no execution or scheduling path.
        """

        return self._channels.get(str(channel_id))

    def dispatch(
        self,
        expression: KoyoriExpression,
        *,
        selected_channels: Sequence[str] | None = None,
    ) -> ExpressionDispatchReceipt:
        now = int(self._now_ms())
        if selected_channels is None:
            selected = self.policy.select_channels(expression)
        else:
            ordered: list[str] = []
            seen: set[str] = set()
            for value in selected_channels:
                channel_id = str(value).strip()
                if channel_id and channel_id not in seen:
                    ordered.append(channel_id)
                    seen.add(channel_id)
            selected = tuple(ordered)
        if expression.expires_at_ms and now >= expression.expires_at_ms:
            return ExpressionDispatchReceipt(
                expression_id=expression.expression_id,
                policy_id=self.policy.policy_id,
                state=ExpressionLifecycleState.EXPIRED,
                terminal_reason="expression_expired_before_presentation",
                selected_channels=selected,
                channel_results=(),
                emitted_at_ms=now,
            )

        results: list[ExpressionChannelResult] = []
        for channel_id in selected:
            channel = self._channels.get(channel_id)
            if channel is None:
                results.append(
                    ExpressionChannelResult(
                        channel_id=channel_id,
                        state=ExpressionLifecycleState.FAILED,
                        presented=False,
                        detail="channel_not_registered",
                        started_at_ms=now,
                        finished_at_ms=now,
                    )
                )
                continue
            results.append(channel.present(expression))

        accepted = sum(1 for item in results if item.presented)
        failures = sum(1 for item in results if item.state is ExpressionLifecycleState.FAILED)
        pending_states = [item.state for item in results if item.state in (ExpressionLifecycleState.QUEUED, ExpressionLifecycleState.PRESENTING)]
        if pending_states:
            state = ExpressionLifecycleState.PRESENTING if ExpressionLifecycleState.PRESENTING in pending_states else ExpressionLifecycleState.QUEUED
            terminal_reason = "presentation_in_progress" if failures == 0 else "presentation_in_progress_with_channel_failure"
        elif accepted:
            state = ExpressionLifecycleState.COMPLETED
            terminal_reason = "presented" if failures == 0 else "presented_with_channel_failure"
        else:
            state = ExpressionLifecycleState.FAILED
            terminal_reason = "no_selected_channel_presented"
        return ExpressionDispatchReceipt(
            expression_id=expression.expression_id,
            policy_id=self.policy.policy_id,
            state=state,
            terminal_reason=terminal_reason,
            selected_channels=selected,
            channel_results=tuple(results),
            emitted_at_ms=int(self._now_ms()),
        )


def expression_diagnostics(receipt: ExpressionDispatchReceipt | Mapping[str, object] | None) -> dict[str, object]:
    if receipt is None:
        return {}
    payload = receipt.to_dict() if isinstance(receipt, ExpressionDispatchReceipt) else dict(receipt)
    return {
        "schema": payload.get("schema", ""),
        "expression_id": payload.get("expression_id", ""),
        "state": payload.get("state", ""),
        "terminal_reason": payload.get("terminal_reason", ""),
        "decision": payload.get("decision", ""),
        "selected_channels": list(payload.get("selected_channels", []) or []),
        "quiet_suppressed_channels": list(payload.get("quiet_suppressed_channels", []) or []),
        "privacy_suppressed_channels": list(payload.get("privacy_suppressed_channels", []) or []),
        "dedupe_of": payload.get("dedupe_of", ""),
        "superseded_expression_ids": list(payload.get("superseded_expression_ids", []) or []),
        "interrupted_expression_ids": list(payload.get("interrupted_expression_ids", []) or []),
        "channel_results": list(payload.get("channel_results", []) or []),
        "queue_enabled": bool(payload.get("queue_enabled", False)),
        "scheduler_enabled": bool(payload.get("scheduler_enabled", False)),
        "history_durable": bool(payload.get("history_durable", False)),
        "restart_replay_enabled": bool(payload.get("restart_replay_enabled", False)),
        "execution_authority": False,
    }
