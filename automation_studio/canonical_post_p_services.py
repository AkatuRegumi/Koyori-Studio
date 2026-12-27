from __future__ import annotations

from copy import deepcopy
from functools import partial
from pathlib import Path
import time
from typing import Any, Callable

from automation_studio.approved_target_preparation import ApprovedApplicationTargetResolutionService
from automation_studio.authoritative_visual_coordinates import screen_point_in_region
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.deterministic_desktop_operator import (
    DeterministicDesktopTargetLifecycleService,
    DeterministicTargetResolutionService,
)
from automation_studio.natural_language_goal_adapter import (
    ConstrainedLLMNaturalLanguageGoalAdapter,
    DeterministicNaturalLanguageGoalAdapter,
    NaturalLanguageGoalAdapterResult,
)
from automation_studio.strategy_memory import (
    StrategyEpisodeCommitService,
    StrategySelectionService,
    VerifiedStrategyMemoryStore,
    confirm_strategy_memory_commit,
)
from automation_studio.strategy_decision_projection import StrategyUtilityProjectionService


EnvironmentProvider = Callable[[BlueprintV2Project, Any], dict[str, Any]]
ConstrainedProviderResolver = Callable[[str, str], Callable[[dict[str, Any]], Any] | None]


def _window_environment(window_service: Any) -> dict[str, Any]:
    windows: list[dict[str, Any]] = []
    if window_service is not None:
        try:
            infos = list(window_service.list_windows(include_noise=True))
        except Exception:
            infos = []
        for info in infos:
            executable = str(getattr(info, "process_executable", "") or "")
            process_name = Path(executable).name if executable else ""
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            available = not window_service.is_window_minimized(hwnd) if hasattr(window_service, "is_window_minimized") else True
            windows.append(
                {
                    "window_id": f"hwnd:{hwnd:x}",
                    "target_identity": f"window:{hwnd:x}",
                    "hwnd": hwnd,
                    "title": str(getattr(info, "title", "") or ""),
                    "class_name": str(getattr(info, "class_name", "") or ""),
                    "process_name": process_name,
                    "process_id": int(getattr(info, "process_id", 0) or 0),
                    "generation": 1,
                    "healthy": True,
                    "available": available,
                    "environment_identity": "local_desktop",
                }
            )
    return {
        "schema": "desktop_operator_environment_v0_1",
        "environment_identity": "local_desktop",
        "windows": windows,
        "bindings": [],
        "resources": [],
    }


def build_environment_snapshot(
    project: BlueprintV2Project,
    window_service: Any,
    *,
    environment_provider: EnvironmentProvider | None = None,
) -> dict[str, Any]:
    if environment_provider is not None:
        supplied = environment_provider(project, window_service)
        if not isinstance(supplied, dict):
            raise TypeError("canonical post-P environment provider must return a dict")
        return deepcopy(supplied)
    environment = _window_environment(window_service)
    saved = dict(getattr(project, "meta", {}) or {}).get("desktop_operator_environment")
    if isinstance(saved, dict):
        # Explicit project-owned deterministic entries may supplement live windows.
        for key in ("windows", "bindings", "resources"):
            items = saved.get(key)
            if isinstance(items, list):
                environment[key].extend(deepcopy([item for item in items if isinstance(item, dict)]))
        identity = str(saved.get("environment_identity", "") or "")
        if identity:
            environment["environment_identity"] = identity
    return environment


class CanonicalNaturalLanguageGoalAdapter:
    """One host-owned adapter authority for deterministic and constrained profiles."""

    def __init__(self, provider_resolver: ConstrainedProviderResolver | None = None) -> None:
        self._deterministic = DeterministicNaturalLanguageGoalAdapter()
        self._provider_resolver = provider_resolver

    def adapt(
        self,
        user_goal_text: dict[str, Any],
        profile: dict[str, Any],
        run_id: str,
        invocation_id: str,
        node_id: str,
    ) -> NaturalLanguageGoalAdapterResult:
        mode = str(profile.get("adapter_mode", "") or "")
        if mode == "deterministic_phrase_map":
            return self._deterministic.adapt(
                user_goal_text, profile, run_id, invocation_id, node_id
            )
        if mode == "schema_constrained_llm":
            provider = None
            if self._provider_resolver is not None:
                provider = self._provider_resolver(
                    str(profile.get("model_provider_id", "") or ""),
                    str(profile.get("model_id", "") or ""),
                )
            return ConstrainedLLMNaturalLanguageGoalAdapter(provider).adapt(
                user_goal_text, profile, run_id, invocation_id, node_id
            )
        return NaturalLanguageGoalAdapterResult(
            False,
            error_code="GOAL_ADAPTER_PROFILE_MODE_UNSUPPORTED",
            detail=f"unsupported adapter_mode={mode!r}",
        )


class CanonicalDesktopTargetHandoff:
    """The consumed window for one canonical run."""

    def __init__(self, *, scope, window_service, capture, actuation, input_runtime, live, monotonic_fn=None,
                 window_check=None):
        self.scope = scope
        self.windows = window_service
        self.capture = capture
        self.actuation = actuation
        self.input_runtime = input_runtime
        self.live = live
        self.monotonic = monotonic_fn or time.monotonic
        self.window_check = window_check
        self.active = None
        self.last_observation = None

    def _check_window(self, hwnd, process_id, class_name, *, foreground):
        window = self.windows.window_info(hwnd)
        if (window is None or not process_id or window.process_id != process_id
                or window.class_name != class_name or self.windows.is_window_minimized(hwnd)
                or window.rect.width <= 0 or window.rect.height <= 0
                or window.client_rect is None or window.client_rect.width <= 0 or window.client_rect.height <= 0):
            return None, "DESKTOP_HANDOFF_TARGET_UNAVAILABLE"
        if self.scope == "DISPLAY":
            bounds = self.capture.provider.current_scope_geometry()["region"]
            if not all(screen_point_in_region(point, bounds) for point in (
                (window.rect.left, window.rect.top), (window.rect.right - 1, window.rect.bottom - 1),
            )):
                return None, "DESKTOP_HANDOFF_TARGET_OUTSIDE_DISPLAY"
        if foreground:
            current = self.windows.foreground_window()
            if current is None or current.hwnd != hwnd:
                return None, "DESKTOP_HANDOFF_FOREGROUND_CHANGED"
        if self.window_check is not None and (reason := self.window_check(window)):
            return None, reason
        return window, ""

    def consume(self, binding):
        metadata = binding["metadata"]
        hwnd = int(metadata["hwnd"])
        if self.scope == "WINDOW":
            provider = self.capture.provider if self.capture is not None else None
            window = getattr(provider, "resolved_window", None)
            if self.input_runtime is not None and self.input_runtime.real_input:
                window = self.input_runtime._current_bound_window()
            if not hwnd or hwnd != getattr(window, "hwnd", None):
                return {"error_code": "WINDOW_SCOPE_CROSS_TARGET_HANDOFF_FORBIDDEN"}
            return {}

        if not self.actuation.release_held_input("desktop_target_handoff"):
            return {"error_code": "DESKTOP_HANDOFF_RELEASE_UNCONFIRMED"}
        if self.live and (self.input_runtime is None or self.input_runtime.authorization is None):
            return {"error_code": "DESKTOP_HANDOFF_SUPERVISED_AUTHORIZATION_REQUIRED"}
        side_effect = binding["side_effect_policy"]
        if self.live and side_effect not in {"OBSERVE", "FOCUS_WINDOW", "LAUNCH_APPLICATION"}:
            return {"error_code": "DESKTOP_HANDOFF_FOCUS_NOT_ADMITTED"}
        process_id, class_name = metadata["process_id"], metadata["class_name"]
        window, reason = self._check_window(hwnd, process_id, class_name,
                                            foreground=self.live and side_effect == "OBSERVE")
        if reason:
            return {"error_code": reason, "unavailable": reason == "DESKTOP_HANDOFF_TARGET_UNAVAILABLE"}
        activation = {}
        if self.live:
            runtime = self.input_runtime
            # An explicit supervised focus consumes its grant. Existing P5
            # binding preparation has its own side-effect grant and is not a HID action.
            counts_focus = side_effect != "OBSERVE" and "focus_window" in runtime.policy.allowed_actions
            reason = runtime._supervision_reason(check_action_budget=counts_focus)
            if reason:
                return {"error_code": reason}
            now_ms = int(runtime.now_ms())
            try:
                runtime.authorization.validate_for(runtime.policy, run_id=runtime.run_id, now_ms=now_ms)
            except ValueError as exc:
                return {"error_code": f"SUPERVISED_DESKTOP_IO_AUTHORIZATION_INVALID:{exc}"}
            if counts_focus:
                if not runtime._consume_rate_budget(now_ms):
                    return {"error_code": "SUPERVISED_DESKTOP_IO_ACTION_RATE_EXHAUSTED"}
                runtime.action_count += 1
        if self.live and side_effect != "OBSERVE":
            from automation_studio.services.input_service import _activate_foreground_window_bounded

            ok, _ = _activate_foreground_window_bounded(hwnd, metadata=activation, mode="if_needed", settle_ms=50)
            if not ok:
                return {"error_code": "DESKTOP_HANDOFF_FOREGROUND_ACTIVATION_FAILED", "unavailable": True}
            window, reason = self._check_window(hwnd, process_id, class_name, foreground=True)
            if reason:
                return {"error_code": reason, "unavailable": reason != "DESKTOP_HANDOFF_TARGET_OUTSIDE_DISPLAY"}
            reason = self.input_runtime._supervision_reason(check_action_budget=False)
            if reason:
                return {"error_code": reason}
        self.capture.scene_source.invalidate_target_observation()
        self.capture.provider.advance_target_generation()
        generation = self.active["target_handoff_generation"] + 1 if self.active else 1
        self.active = {
            "binding_id": binding["binding_id"], "target_identity": binding["target_identity"],
            "hwnd": hwnd, "process_id": process_id, "class_name": class_name,
            "target_handoff_generation": generation, "committed_at": self.monotonic(),
            "rect": window.rect.to_xywh(), "client_rect": window.client_rect.to_xywh(),
        }
        self.last_observation = None
        return {"target_handoff_generation": generation, "hwnd": hwnd, "process_id": process_id, **activation,
                "rect": list(self.active["rect"]), "client_rect": list(self.active["client_rect"]),
                "previous_input_release_confirmed": True, "foreground_verified": self.live}

    def observation_context(self):
        if self.active is None:
            return {}
        window, reason = self._check_window(
            self.active["hwnd"], self.active["process_id"], self.active["class_name"], foreground=self.live,
        )
        if reason:
            raise RuntimeError(reason)
        rect = window.client_rect.to_xywh()
        return {
            "target_handoff_generation": self.active["target_handoff_generation"],
            "target_handoff_hwnd": window.hwnd,
            "target_handoff_identity": self.active["target_identity"],
            "target_handoff_client_rect": ",".join(map(str, rect)),
        }

    def foreground_matches(self) -> bool:
        if self.active is None:
            return True
        current = self.windows.foreground_window()
        if current is None or current.hwnd != self.active["hwnd"]:
            return False
        return self.window_check is None or (
            current.process_id == self.active["process_id"] and not self.window_check(current)
        )


class _LazyDesktopTargetLifecycle:
    """Defer live Win32 window enumeration until a desktop-operator node actually resolves."""

    def __init__(self, factory: Callable[[], DeterministicDesktopTargetLifecycleService]) -> None:
        self._factory = factory
        self._inner: DeterministicDesktopTargetLifecycleService | None = None
        self._pending_handoff: Any = None

    def _ensure(self) -> DeterministicDesktopTargetLifecycleService:
        if self._inner is None:
            inner = self._factory()
            if self._pending_handoff is not None:
                inner.handoff = self._pending_handoff
                self._pending_handoff = None
            self._inner = inner
        return self._inner

    @property
    def handoff(self) -> Any:
        return self._inner.handoff if self._inner is not None else self._pending_handoff

    @handoff.setter
    def handoff(self, value: Any) -> None:
        if self._inner is not None:
            self._inner.handoff = value
        else:
            self._pending_handoff = value

    def resolve(self, *args: Any, **kwargs: Any) -> Any:
        return self._ensure().resolve(*args, **kwargs)

    def admit(self, *args: Any, **kwargs: Any) -> Any:
        return self._ensure().admit(*args, **kwargs)

    def consume(self, *args: Any, **kwargs: Any) -> Any:
        return self._ensure().consume(*args, **kwargs)

    def recover(self, *args: Any, **kwargs: Any) -> Any:
        return self._ensure().recover(*args, **kwargs)

    def confirm(self, *args: Any, **kwargs: Any) -> Any:
        return self._ensure().confirm(*args, **kwargs)


def build_canonical_post_p_services(
    *,
    project: BlueprintV2Project,
    run_id: str,
    window_service: Any,
    strategy_memory: VerifiedStrategyMemoryStore,
    environment_provider: EnvironmentProvider | None = None,
    constrained_provider_resolver: ConstrainedProviderResolver | None = None,
    strategy_memory_commit_authorized: bool = True,
    training_enabled: bool | None = None,
    approved_application_ids: tuple[str, ...] = (),
    operator_armed: bool = False,
    prepare_environment: Callable[..., Any] | None = None,
) -> RuntimeServiceBundle:
    """Materialize P5/P6/P7 host services for one canonical application run.

    These are capability services only. They receive no RuntimePlan, choose no
    Blueprint path and never create a second dispatcher or Runner.
    """

    issuer = f"canonical.desktop.operator:{run_id}"

    def rebuild_environment(signal: dict[str, Any], _request: dict[str, Any]) -> dict[str, Any]:
        environment = build_environment_snapshot(
            project, window_service, environment_provider=environment_provider
        )
        if str(signal["reason"]).startswith("DESKTOP_HANDOFF_"):
            for item in environment["windows"]:
                item["generation"] = max(item["generation"], int(signal["expected_generation"]) + 1)
        return environment

    def _build_lifecycle() -> DeterministicDesktopTargetLifecycleService:
        environment = build_environment_snapshot(
            project, window_service, environment_provider=environment_provider
        )
        resolver = (
            ApprovedApplicationTargetResolutionService(
                environment, issuer_id=issuer, approved_application_ids=approved_application_ids,
                operator_armed=operator_armed, prepare_environment=prepare_environment,
            )
            if approved_application_ids and operator_armed and prepare_environment is not None
            else DeterministicTargetResolutionService(environment, issuer_id=issuer)
        )
        return DeterministicDesktopTargetLifecycleService(
            resolver,
            rebuild_environment=rebuild_environment,
            # Canonical product runs do not fabricate target loss. Loss is admitted
            # only when the target has actually become unavailable/invalidated.
            invalidate_generation=-1,
        )

    lifecycle: Any = (
        _build_lifecycle()
        if environment_provider is not None
        else _LazyDesktopTargetLifecycle(_build_lifecycle)
    )
    run_snapshot = strategy_memory.immutable_snapshot()
    selector = StrategySelectionService(strategy_memory, run_snapshot=run_snapshot)
    utility_projector = StrategyUtilityProjectionService(
        run_snapshot,
        training_enabled=training_enabled,
    )

    def _advance_run_snapshot(new_snapshot: dict[str, Any]) -> None:
        selector.advance_snapshot(new_snapshot)
        utility_projector.advance_snapshot(new_snapshot)

    effective_commit_authorized = (
        False if training_enabled is False else bool(strategy_memory_commit_authorized)
    )
    committer = StrategyEpisodeCommitService(
        strategy_memory,
        defer_until_run_terminal=True,
        run_snapshot=run_snapshot,
        on_snapshot_advanced=_advance_run_snapshot,
        commit_authorized=effective_commit_authorized,
    )
    language_adapter = CanonicalNaturalLanguageGoalAdapter(constrained_provider_resolver)
    return RuntimeServiceBundle(
        desktop_operator_resolver=lifecycle.resolve,
        desktop_target_admitter=lifecycle.admit,
        desktop_target_consumer=lifecycle.consume,
        desktop_target_lifecycle=lifecycle,
        desktop_operator_recovery_resolver=lifecycle.recover,
        desktop_recovery_confirmer=lifecycle.confirm,
        strategy_selector=lambda request, profile, policy, run, invocation, node: selector.select(
            request, profile, policy, run_id=run, invocation_id=invocation, node_id=node
        ),
        strategy_utility_projector=utility_projector.project,
        strategy_episode_committer=lambda selection, binding, ready, health, consumption, policy, unavailable, run, invocation, node: committer.commit(
            selection, binding, ready, health, consumption, policy,
            run_id=run, invocation_id=invocation, node_id=node,
            target_unavailable_signal=unavailable
        ),
        strategy_candidate_episode_committer=lambda active_intent, dispatch_evidence, policy, run, invocation, node: committer.commit_candidate_dispatch(
            active_intent, dispatch_evidence, policy,
            run_id=run, invocation_id=invocation, node_id=node,
        ),
        strategy_episode_checkpoint_committer=lambda active_intent, dispatch_evidence, policy, run, invocation, node, episode_kind, episode_id, verdict, interrupted, duration_ms: committer.commit_orchestrator_episode_checkpoint(
            active_intent,
            dispatch_evidence,
            policy,
            run_id=run,
            invocation_id=invocation,
            node_id=node,
            episode_kind=episode_kind,
            orchestrator_episode_id=episode_id,
            verdict=verdict,
            interrupted=interrupted,
            duration_ms=duration_ms,
        ),
        strategy_commit_confirmer=confirm_strategy_memory_commit,
        strategy_terminal_finalizer=partial(committer.finalize_run_terminal, commit_authorized=effective_commit_authorized),
        natural_language_goal_adapter=language_adapter.adapt,
    )
