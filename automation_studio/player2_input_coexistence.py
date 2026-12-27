from __future__ import annotations

"""P2S2 Player-1 / Player-2 physical-HID coexistence fence.

This module owns no input backend and never emits input.  It composes the
existing InputOwnership lease with product-supplied cancellation and terminal
release callbacks.

Player-1 physical activity is an external higher-priority fact.  It is *not*
represented as a fake second InputOwnership owner because human hardware input
does not flow through Koyori's software output lease.

Takeover ordering is fail-closed:

    Player-1 activity observed
    -> request Player-2 cancellation/preemption
    -> invoke existing Player-2 terminal input release
    -> verify existing InputOwnership clean
    -> acknowledge safe takeover

Handback is never automatic.  Player-1 must be observed idle, a quiet period
must elapse, and a caller must explicitly request Player-2 control again.
"""

from dataclasses import dataclass, field
import time
from typing import Any, Callable, Mapping

from automation_studio.actuation_authority import ACTUATION_OWNERSHIP_PHYSICAL_HID
from automation_studio.input_ownership import InputOwnership


PLAYER2_INPUT_COEXISTENCE_CONTRACT = (
    "p2s2_player1_external_physical_activity_higher_priority_fence_existing_inputownership_"
    "cancel_then_terminal_release_then_clean_verify_explicit_quiet_period_handback_no_fake_human_owner_"
    "no_auto_reacquire_scheduler_second_input_truth_runner_or_brain_input_authority_v0_1"
)
PLAYER2_INPUT_COEXISTENCE_RESULT_SCHEMA = "player2_input_coexistence_result_v0_1"
PLAYER2_INPUT_COEXISTENCE_EVENT_SCHEMA = "player2_input_coexistence_event_v0_1"
PLAYER2_INPUT_OWNER_DEFAULT = "koyori_player2"
DEFAULT_HANDBACK_QUIET_MS = 750
MAX_EVENT_TRACE = 256

CancelPlayer2 = Callable[[str], bool]
ReleasePlayer2Input = Callable[[str], bool]


class Player2InputCoexistenceError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Player2InputCoexistenceEvent:
    event: str
    at_ms: int
    reason: str = ""
    detail: str = ""
    schema: str = PLAYER2_INPUT_COEXISTENCE_EVENT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "event": self.event,
            "at_ms": int(self.at_ms),
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class Player2InputCoexistenceResult:
    ok: bool
    status: str
    reason: str
    player1_active: bool
    player2_has_lease: bool
    input_clean: bool
    handback_not_before_ms: int
    cancellation_requested: bool = False
    cancellation_ok: bool = False
    release_requested: bool = False
    release_ok: bool = False
    schema: str = PLAYER2_INPUT_COEXISTENCE_RESULT_SCHEMA
    contract: str = PLAYER2_INPUT_COEXISTENCE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "status": self.status,
            "reason": self.reason,
            "player1_active": bool(self.player1_active),
            "player2_has_lease": bool(self.player2_has_lease),
            "input_clean": bool(self.input_clean),
            "handback_not_before_ms": int(self.handback_not_before_ms),
            "cancellation_requested": bool(self.cancellation_requested),
            "cancellation_ok": bool(self.cancellation_ok),
            "release_requested": bool(self.release_requested),
            "release_ok": bool(self.release_ok),
            "human_is_software_input_owner": False,
            "physical_hid_domain": True,
            "automatic_reacquire": False,
            "background_scheduler": False,
        }


class Player2InputCoexistenceCoordinator:
    """Explicit-call Player-1 priority fence over one existing InputOwnership."""

    def __init__(
        self,
        ownership: InputOwnership,
        *,
        cancel_player2: CancelPlayer2,
        release_player2_input: ReleasePlayer2Input,
        player2_owner: str = PLAYER2_INPUT_OWNER_DEFAULT,
        handback_quiet_ms: int = DEFAULT_HANDBACK_QUIET_MS,
    ) -> None:
        if not isinstance(ownership, InputOwnership):
            raise TypeError("P2S2_INPUT_OWNERSHIP_REQUIRED")
        if not callable(cancel_player2):
            raise TypeError("P2S2_CANCEL_CALLBACK_REQUIRED")
        if not callable(release_player2_input):
            raise TypeError("P2S2_RELEASE_CALLBACK_REQUIRED")
        owner = str(player2_owner or "").strip()
        if not owner:
            raise Player2InputCoexistenceError("P2S2_PLAYER2_OWNER_REQUIRED")
        if isinstance(handback_quiet_ms, bool) or not 0 <= int(handback_quiet_ms) <= 60_000:
            raise Player2InputCoexistenceError("P2S2_HANDBACK_QUIET_MS_INVALID")

        self._ownership = ownership
        self._cancel_player2 = cancel_player2
        self._release_player2_input = release_player2_input
        self._player2_owner = owner
        self._handback_quiet_ms = int(handback_quiet_ms)
        self._player1_active = False
        self._last_player1_activity_ms = 0
        self._handback_not_before_ms = 0
        self._events: list[Player2InputCoexistenceEvent] = []
        # Detached projection of the canonical receipt, never cleanup authority.
        self._terminal_run_id = ""
        self._terminal_cleanup_receipt: dict[str, Any] = {}

    @property
    def ownership(self) -> InputOwnership:
        return self._ownership

    @property
    def player2_owner(self) -> str:
        return self._player2_owner

    @property
    def player1_active(self) -> bool:
        return self._player1_active

    @property
    def player2_has_lease(self) -> bool:
        return self._ownership.current_owner == self._player2_owner

    @property
    def events(self) -> tuple[Player2InputCoexistenceEvent, ...]:
        return tuple(self._events)

    def _record(self, event: str, at_ms: int, *, reason: str = "", detail: str = "") -> None:
        self._events.append(
            Player2InputCoexistenceEvent(
                event=str(event),
                at_ms=int(at_ms),
                reason=str(reason),
                detail=str(detail),
            )
        )
        overflow = len(self._events) - MAX_EVENT_TRACE
        if overflow > 0:
            del self._events[:overflow]

    def _result(
        self,
        *,
        ok: bool,
        status: str,
        reason: str,
        cancellation_requested: bool = False,
        cancellation_ok: bool = False,
        release_requested: bool = False,
        release_ok: bool = False,
        input_clean: bool | None = None,
    ) -> Player2InputCoexistenceResult:
        return Player2InputCoexistenceResult(
            ok=ok,
            status=status,
            reason=reason,
            player1_active=self._player1_active,
            player2_has_lease=self.player2_has_lease,
            input_clean=self._body_clean() if input_clean is None else input_clean,
            handback_not_before_ms=self._handback_not_before_ms,
            cancellation_requested=cancellation_requested,
            cancellation_ok=cancellation_ok,
            release_requested=release_requested,
            release_ok=release_ok,
        )

    def _body_clean(self) -> bool:
        from automation_studio.blueprint_runtime_product import (
            CANONICAL_TERMINAL_CLEANUP_SCHEMA, CANONICAL_TERMINAL_CLEANUP_CONTRACT,
        )
        receipt = self._terminal_cleanup_receipt
        return bool(self._ownership.clean and (
            not self._terminal_run_id or (
                receipt.get("run_id") == self._terminal_run_id
                and receipt.get("schema") == CANONICAL_TERMINAL_CLEANUP_SCHEMA
                and receipt.get("contract") == CANONICAL_TERMINAL_CLEANUP_CONTRACT
                and receipt.get("cleanup_complete") is True
                and receipt.get("terminal_input_release_confirmed") is True
            )
        ))

    def request_player2_control(
        self,
        *,
        now_ms: int | None = None,
        reason: str = "explicit_player2_control_request",
    ) -> Player2InputCoexistenceResult:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")

        self._record("player2_control_requested", now, reason=reason)
        if self._player1_active:
            self._record("player2_control_denied", now, reason="player1_active")
            return self._result(
                ok=False,
                status="DENIED",
                reason="PLAYER1_ACTIVE",
            )
        if now < self._handback_not_before_ms:
            self._record("player2_control_denied", now, reason="handback_quiet_period")
            return self._result(
                ok=False,
                status="DENIED",
                reason="HANDBACK_QUIET_PERIOD",
            )
        if not self._body_clean():
            if self._ownership.current_owner == self._player2_owner:
                reason_code = "PLAYER2_INPUT_NOT_CLEAN"
            else:
                reason_code = "INPUT_OWNED_BY_OTHER_SOFTWARE_OWNER"
            self._record("player2_control_denied", now, reason=reason_code)
            return self._result(
                ok=False,
                status="DENIED",
                reason=reason_code,
            )
        if not self._ownership.acquire(self._player2_owner):
            self._record("player2_control_denied", now, reason="input_lease_acquire_failed")
            return self._result(
                ok=False,
                status="DENIED",
                reason="INPUT_LEASE_ACQUIRE_FAILED",
            )
        self._record("player2_control_granted", now, reason=reason)
        return self._result(
            ok=True,
            status="GRANTED",
            reason="PLAYER2_CONTROL_GRANTED",
        )

    def admit_player2_turn(
        self,
        *,
        now_ms: int | None = None,
        reason: str = "explicit_player2_turn_admission",
    ) -> Player2InputCoexistenceResult:
        """Admit one Player-2 turn without pre-acquiring the body runtime owner.

        The canonical DesktopActuationProduct remains the sole owner allocator for
        actual Generic/Atomic/Supervised output families. This method is only the
        Player-1 priority fence in front of that body.
        """
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")
        self._record("player2_turn_admission_requested", now, reason=reason)
        if self._player1_active:
            self._record("player2_turn_admission_denied", now, reason="player1_active")
            return self._result(ok=False, status="DENIED", reason="PLAYER1_ACTIVE")
        if now < self._handback_not_before_ms:
            self._record("player2_turn_admission_denied", now, reason="handback_quiet_period")
            return self._result(ok=False, status="DENIED", reason="HANDBACK_QUIET_PERIOD")
        if not self._body_clean():
            self._record("player2_turn_admission_denied", now, reason="body_input_not_clean")
            return self._result(ok=False, status="DENIED", reason="PLAYER2_INPUT_NOT_CLEAN")
        self._record("player2_turn_admitted", now, reason=reason)
        return self._result(ok=True, status="ADMITTED", reason="PLAYER2_TURN_ADMITTED")

    def verify_player2_turn_terminal_clean(
        self,
        *,
        run_id: str,
        cleanup_receipt: Mapping[str, Any] | None,
        now_ms: int | None = None,
        reason: str = "player2_turn_terminal_verify",
    ) -> Player2InputCoexistenceResult:
        """Verify canonical body cleanup without claiming the runtime owner."""
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")
        from automation_studio.blueprint_runtime_product import (
            CANONICAL_TERMINAL_CLEANUP_SCHEMA, CANONICAL_TERMINAL_CLEANUP_CONTRACT,
        )
        if not str(run_id or "").strip():
            raise Player2InputCoexistenceError("P2S2_TERMINAL_RUN_ID_REQUIRED")
        self._terminal_run_id = str(run_id).strip()
        self._terminal_cleanup_receipt = dict(cleanup_receipt or {})
        receipt = self._terminal_cleanup_receipt
        clean = bool(
            self._terminal_run_id
            and receipt.get("schema") == CANONICAL_TERMINAL_CLEANUP_SCHEMA
            and receipt.get("contract") == CANONICAL_TERMINAL_CLEANUP_CONTRACT
            and self._body_clean()
        )
        self._record(
            "player2_turn_terminal_clean_verified" if clean else "player2_turn_terminal_dirty",
            now,
            reason=reason,
        )
        return self._result(
            ok=clean,
            status="BODY_CLEAN" if clean else "BLOCKED_DIRTY_INPUT",
            reason="PLAYER2_BODY_CLEAN" if clean else "PLAYER2_BODY_NOT_CLEAN",
            release_requested=False,
            release_ok=False,
            input_clean=clean,
        )

    def observe_player1_activity_fence(
        self,
        *,
        now_ms: int | None = None,
        source_ref: str = "",
    ) -> Player2InputCoexistenceResult:
        """Set the live Player-1 priority fence without releasing a runtime owner.

        P2S3 uses this while canonical body runtimes own their own run-scoped
        InputOwnership identity. Supervised body execution consumes the same
        state through its existing human_takeover_requested callback and performs
        its own terminal cleanup.
        """
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")
        self._player1_active = True
        self._last_player1_activity_ms = now
        self._handback_not_before_ms = 0
        self._record("player1_activity_fence_observed", now, detail=str(source_ref or ""))
        return self._result(
            ok=True,
            status="PLAYER1_ACTIVE",
            reason="PLAYER1_ACTIVITY_FENCE_SET",
        )

    def observe_player1_activity(
        self,
        *,
        now_ms: int | None = None,
        source_ref: str = "",
    ) -> Player2InputCoexistenceResult:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")

        self._player1_active = True
        self._last_player1_activity_ms = now
        self._handback_not_before_ms = 0
        self._record("player1_activity_observed", now, detail=str(source_ref or ""))

        if (
            self._ownership.current_owner is not None
            and self._ownership.current_owner != self._player2_owner
        ):
            self._record(
                "player1_takeover_not_clean",
                now,
                reason="foreign_software_input_owner_present",
            )
            return self._result(
                ok=False,
                status="BLOCKED_DIRTY_INPUT",
                reason="FOREIGN_SOFTWARE_INPUT_OWNER_PRESENT",
            )

        if not self.player2_has_lease and self._body_clean():
            self._record("player1_takeover_acknowledged", now, reason="player2_not_holding_input")
            return self._result(
                ok=True,
                status="PLAYER1_ACTIVE",
                reason="PLAYER1_ACTIVITY_BLOCKS_PLAYER2",
            )

        cancellation_requested = self.player2_has_lease
        cancellation_ok = True
        if cancellation_requested:
            self._record("player2_cancellation_requested", now, reason="player1_takeover")
            try:
                cancellation_ok = bool(self._cancel_player2("player1_takeover"))
            except Exception:
                cancellation_ok = False
            self._record(
                "player2_cancellation_completed",
                now,
                reason="ok" if cancellation_ok else "failed",
            )

        release_requested = self.player2_has_lease or not self._ownership.clean
        release_ok = True
        if release_requested:
            self._record("player2_input_release_requested", now, reason="player1_takeover")
            try:
                release_ok = bool(self._release_player2_input("player1_takeover"))
            except Exception:
                release_ok = False
            self._record(
                "player2_input_release_completed",
                now,
                reason="ok" if release_ok else "failed",
            )

        clean = self._body_clean()
        if clean:
            self._record("input_clean_verified", now, reason="player1_takeover")
        safe = bool(cancellation_ok and release_ok and clean)
        if safe:
            self._record("player1_takeover_acknowledged", now, reason="player2_released_cleanly")
            return self._result(
                ok=True,
                status="PLAYER1_ACTIVE",
                reason="PLAYER1_TAKEOVER_ACKNOWLEDGED",
                cancellation_requested=cancellation_requested,
                cancellation_ok=cancellation_ok,
                release_requested=release_requested,
                release_ok=release_ok,
            )

        self._record("player1_takeover_not_clean", now, reason="player2_release_incomplete")
        return self._result(
            ok=False,
            status="BLOCKED_DIRTY_INPUT",
            reason="PLAYER2_RELEASE_NOT_CLEAN",
            cancellation_requested=cancellation_requested,
            cancellation_ok=cancellation_ok,
            release_requested=release_requested,
            release_ok=release_ok,
        )

    def observe_player1_idle(
        self,
        *,
        now_ms: int | None = None,
        source_ref: str = "",
    ) -> Player2InputCoexistenceResult:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")
        self._player1_active = False
        self._handback_not_before_ms = now + self._handback_quiet_ms
        self._record("player1_idle_observed", now, detail=str(source_ref or ""))
        self._record(
            "player2_handback_waiting",
            now,
            reason=f"quiet_until:{self._handback_not_before_ms}",
        )
        return self._result(
            ok=self._body_clean(),
            status="WAITING_HANDBACK",
            reason=(
                "HANDBACK_QUIET_PERIOD_STARTED"
                if self._body_clean()
                else "INPUT_NOT_CLEAN"
            ),
        )

    def release_player2_control(
        self,
        *,
        now_ms: int | None = None,
        reason: str = "player2_turn_complete",
    ) -> Player2InputCoexistenceResult:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2InputCoexistenceError("P2S2_NOW_INVALID")
        if self._ownership.current_owner is not None and not self.player2_has_lease:
            return self._result(
                ok=False,
                status="BLOCKED_DIRTY_INPUT",
                reason="FOREIGN_SOFTWARE_INPUT_OWNER_PRESENT",
            )
        if not self.player2_has_lease and self._body_clean():
            self._record("player2_control_already_released", now, reason=reason)
            return self._result(
                ok=True,
                status="RELEASED",
                reason="PLAYER2_CONTROL_ALREADY_RELEASED",
            )

        self._record("player2_input_release_requested", now, reason=reason)
        try:
            release_ok = bool(self._release_player2_input(reason))
        except Exception:
            release_ok = False
        clean = self._body_clean()
        self._record(
            "player2_input_release_completed",
            now,
            reason="ok" if release_ok and clean else "failed_or_dirty",
        )
        return self._result(
            ok=bool(release_ok and clean),
            status="RELEASED" if release_ok and clean else "BLOCKED_DIRTY_INPUT",
            reason=(
                "PLAYER2_CONTROL_RELEASED"
                if release_ok and clean
                else "PLAYER2_RELEASE_NOT_CLEAN"
            ),
            release_requested=True,
            release_ok=release_ok,
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": "player2_input_coexistence_diagnostics_v0_1",
            "contract": PLAYER2_INPUT_COEXISTENCE_CONTRACT,
            "ownership_domain": ACTUATION_OWNERSHIP_PHYSICAL_HID,
            "player1_active": self._player1_active,
            "last_player1_activity_ms": int(self._last_player1_activity_ms),
            "handback_not_before_ms": int(self._handback_not_before_ms),
            "player2_has_lease": self.player2_has_lease,
            "input_clean": self._body_clean(),
            "software_input_owner": self._ownership.current_owner or "",
            "human_is_software_input_owner": False,
            "event_count": len(self._events),
            "explicit_call_only": True,
            "automatic_reacquire": False,
            "background_scheduler_present": False,
            "second_input_ownership_truth": False,
            "second_runner_present": False,
            "direct_brain_input_authority": False,
        }


def player2_input_coexistence_authority_facts() -> dict[str, Any]:
    return {
        "schema": "player2_input_coexistence_authority_facts_v0_1",
        "contract": PLAYER2_INPUT_COEXISTENCE_CONTRACT,
        "existing_input_ownership_reused": True,
        "existing_terminal_release_callback_required": True,
        "nonacquiring_turn_admission_available": True,
        "fence_only_player1_signal_available": True,
        "canonical_body_runtime_remains_owner_allocator": True,
        "terminal_clean_verification_without_fake_owner_release": True,
        "player1_external_activity_is_priority_fence": True,
        "human_is_software_input_owner": False,
        "takeover_order_cancel_then_release_then_clean_verify": True,
        "explicit_handback_required": True,
        "quiet_period_required": True,
        "physical_hid_domain_only": True,
        "automatic_reacquire": False,
        "background_scheduler_present": False,
        "second_input_ownership_truth": False,
        "second_runner_present": False,
        "direct_brain_input_authority": False,
        "provider_invocation_present": False,
        "blueprint_authoring_present": False,
    }


__all__ = [
    "PLAYER2_INPUT_COEXISTENCE_CONTRACT",
    "PLAYER2_INPUT_COEXISTENCE_RESULT_SCHEMA",
    "PLAYER2_INPUT_COEXISTENCE_EVENT_SCHEMA",
    "PLAYER2_INPUT_OWNER_DEFAULT",
    "DEFAULT_HANDBACK_QUIET_MS",
    "Player2InputCoexistenceError",
    "Player2InputCoexistenceEvent",
    "Player2InputCoexistenceResult",
    "Player2InputCoexistenceCoordinator",
    "player2_input_coexistence_authority_facts",
]
