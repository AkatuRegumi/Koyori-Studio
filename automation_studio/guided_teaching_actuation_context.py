from __future__ import annotations

"""GTP4 explicit Guided Teaching actuation-context binding.

GTP4 closes the execution-context seam exposed by GT5 without dispatching any
teaching operation.  A user explicitly selects one normal resource-only
Blueprint v2 seed and one canonical supervised execution mode.  The seed stays
normal product truth for OutputTransport / WindowBinding / policy resources.

The binding is process-local and reference-only.  It never guesses a backend,
never mutates the seed, never resolves a different target, never stores a live
HWND/PID lease, never grants operator confirmation, and never invokes Blueprint
materialization, RuntimePlan, Runner, InputService dispatch, Shell or MCP.

For output backends that require an exact window target, binding also requires
an already-resolved product WindowTarget plus an explicit expected profile id.
The live lease is checked only to prove that the seed's saved WindowBinding
recognition criteria agree with the currently selected product target; the
volatile lease itself is not copied into the teaching context.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftAuthoringError,
    BlueprintDraftSeedSnapshot,
    load_blueprint_draft_seed,
)
from automation_studio.capture_source_registry import (
    WINDOW_BINDING_RESOURCE_TYPE,
    CaptureSourceContractError,
    WindowBindingResource,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
)
from automation_studio.io_transport_resources import (
    OUTPUT_TRANSPORT_RESOURCE_TYPE,
    IOTransportContractError,
    OutputTransportResource,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.output_transport_authoring import OutputTransportAuthoringCatalog
from automation_studio.teaching_session import TeachingSessionService


GUIDED_TEACHING_ACTUATION_CONTEXT_SCHEMA = "guided_teaching_actuation_context_v0_1"
GUIDED_TEACHING_ACTUATION_CONTEXT_CONTRACT = (
    "explicit_user_selected_normal_resource_only_blueprint_v2_seed_plus_exact_saved_outputtransport_"
    "and_when_required_exact_current_product_windowtarget_compatibility_process_local_reference_only_"
    "no_backend_guess_no_silent_fallback_no_runtime_lease_persistence_no_operator_confirmation_persistence_"
    "no_blueprint_mutation_no_runtimeplan_no_runner_no_input_no_shell_no_mcp_no_dispatch_v0_1"
)

TEACHING_EXECUTION_MODE_PROFILES: dict[str, dict[str, Any]] = {
    APPLICATION_MODE_DRY_RUN: {
        "display_label": "Dry-run（不发送真实输入）",
        "real_input_confirmation_required": False,
        "target_prepared_flag_on_confirmation": False,
        "emergency_stop_armed_flag_on_confirmation": False,
        "human_takeover_priority_flag_on_confirmation": False,
    },
    APPLICATION_MODE_APPROVED_REAL_INPUT: {
        "display_label": "Approved Real Input",
        "real_input_confirmation_required": True,
        "target_prepared_flag_on_confirmation": True,
        "emergency_stop_armed_flag_on_confirmation": False,
        "human_takeover_priority_flag_on_confirmation": False,
    },
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP: {
        "display_label": "Supervised Broad Desktop",
        "real_input_confirmation_required": True,
        "target_prepared_flag_on_confirmation": True,
        "emergency_stop_armed_flag_on_confirmation": True,
        "human_takeover_priority_flag_on_confirmation": True,
    },
}
SUPPORTED_TEACHING_EXECUTION_MODES = frozenset(TEACHING_EXECUTION_MODE_PROFILES)


def teaching_execution_mode_profile(execution_mode: str) -> dict[str, Any]:
    mode = str(execution_mode or "").strip().lower()
    profile = TEACHING_EXECUTION_MODE_PROFILES.get(mode)
    if profile is None:
        raise GuidedTeachingActuationContextError("GTP4_EXECUTION_MODE_UNSUPPORTED", mode)
    return {"execution_mode": mode, **deepcopy(profile)}

STATUS_UNBOUND = "UNBOUND"
STATUS_READY = "READY"
STATUS_STALE = "STALE"
STATUS_BLOCKED = "BLOCKED"

WindowTargetSnapshotProvider = Callable[[], Mapping[str, Any]]
NowMs = Callable[[], int]


class GuidedTeachingActuationContextError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GTP4_ACTUATION_CONTEXT_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _hash_payload(value: Mapping[str, Any]) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str = "GTP4_TEXT_INVALID", allow_empty: bool = True, max_chars: int = 4096) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingActuationContextError(code)
    return result


def _mapping(value: Any) -> dict[str, Any]:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _basename_lower(value: str) -> str:
    return str(value or "").replace("/", "\\").rsplit("\\", 1)[-1].casefold()


def _window_binding_matches_runtime(binding: WindowBindingResource, lease: Mapping[str, Any]) -> bool:
    title = str(lease.get("current_title", "") or "")
    expected = str(binding.title_value or "")
    left = title.casefold()
    right = expected.casefold()
    mode = str(binding.title_mode or "exact")
    if mode == "exact":
        title_ok = left == right
    elif mode == "contains":
        title_ok = right in left
    elif mode == "prefix":
        title_ok = left.startswith(right)
    elif mode == "suffix":
        title_ok = left.endswith(right)
    else:
        title_ok = False
    if not title_ok:
        return False
    if binding.window_class:
        if str(lease.get("window_class", "") or "").casefold() != binding.window_class.casefold():
            return False
    if binding.process_executable:
        actual = _basename_lower(str(lease.get("process_executable", "") or ""))
        expected_exe = _basename_lower(binding.process_executable)
        if not actual or actual != expected_exe:
            return False
    return True


class GuidedTeachingActuationContextBindingService:
    """Explicit process-local binding of a teaching session to normal product actuation resources."""

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        output_transport_catalog: OutputTransportAuthoringCatalog,
        window_target_snapshot_provider: WindowTargetSnapshotProvider | None = None,
        node_registry: NodeRegistry | None = None,
        now_ms: NowMs | None = None,
        max_bindings: int = 16,
    ) -> None:
        self._teaching = teaching_session_service
        self._output_catalog = output_transport_catalog
        self._window_target_snapshot = window_target_snapshot_provider
        self._registry = node_registry or default_registry()
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._max_bindings = max(1, int(max_bindings))
        self._lock = threading.RLock()
        self._bindings: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []

    def status(self) -> dict[str, Any]:
        with self._lock:
            binding_count = len(self._bindings)
        return {
            "schema": GUIDED_TEACHING_ACTUATION_CONTEXT_SCHEMA,
            "contract": GUIDED_TEACHING_ACTUATION_CONTEXT_CONTRACT,
            "available": True,
            "process_local": True,
            "durable": False,
            "automatic_restart_resume": False,
            "binding_count": binding_count,
            "explicit_seed_blueprint_required": True,
            "explicit_execution_mode_required": True,
            "supported_execution_modes": sorted(SUPPORTED_TEACHING_EXECUTION_MODES),
            "execution_mode_profiles": {
                mode: teaching_execution_mode_profile(mode)
                for mode in sorted(SUPPORTED_TEACHING_EXECUTION_MODES)
            },
            "normal_blueprint_v2_seed_required": True,
            "output_transport_from_seed_only": True,
            "automatic_backend_selection": False,
            "silent_fallback": False,
            "current_product_window_target_reused": True,
            "window_target_autobind": False,
            "window_target_reresolve_performed": False,
            "runtime_window_lease_persisted": False,
            "operator_confirmation_persisted": False,
            "operator_confirmation_granted": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "operation_dispatch_performed": False,
        }

    def _require_session(self, session_id: str) -> dict[str, Any]:
        session = _text(session_id, code="GTP4_SESSION_ID_REQUIRED", allow_empty=False, max_chars=1024)
        snapshot = self._teaching.snapshot(session_id=session)
        if not bool(snapshot.get("found", False)):
            raise GuidedTeachingActuationContextError("GTP4_TEACHING_SESSION_NOT_FOUND", session)
        payload = _mapping(snapshot.get("session"))
        if str(payload.get("session_id", "") or "") != session:
            raise GuidedTeachingActuationContextError("GTP4_TEACHING_SESSION_ID_MISMATCH")
        if str(payload.get("state", "") or "") in {"COMPLETED", "CANCELLED"}:
            raise GuidedTeachingActuationContextError("GTP4_TEACHING_SESSION_TERMINAL")
        return payload

    def _load_seed_context(self, seed_blueprint_path: str | Path) -> tuple[BlueprintDraftSeedSnapshot, OutputTransportResource, WindowBindingResource | None, dict[str, Any]]:
        raw = _text(seed_blueprint_path, code="GTP4_SEED_BLUEPRINT_PATH_REQUIRED", allow_empty=False, max_chars=8192)
        try:
            seed = load_blueprint_draft_seed(raw, self._registry)
        except (OSError, ValueError, BlueprintDraftAuthoringError) as exc:
            raise GuidedTeachingActuationContextError("GTP4_SEED_BLUEPRINT_INVALID", str(exc)) from exc

        output_resources = [item for item in seed.project.resources if item.resource_type == OUTPUT_TRANSPORT_RESOURCE_TYPE]
        if len(output_resources) != 1:
            raise GuidedTeachingActuationContextError(
                "GTP4_EXACTLY_ONE_OUTPUT_TRANSPORT_REQUIRED", str(len(output_resources))
            )
        try:
            output = OutputTransportResource.from_blueprint_resource(output_resources[0])
        except IOTransportContractError as exc:
            raise GuidedTeachingActuationContextError("GTP4_OUTPUT_TRANSPORT_INVALID", str(exc)) from exc
        if output.fallback_policy != "none":
            raise GuidedTeachingActuationContextError("GTP4_OUTPUT_TRANSPORT_SILENT_FALLBACK_FORBIDDEN")

        window_resources = [item for item in seed.project.resources if item.resource_type == WINDOW_BINDING_RESOURCE_TYPE]
        if len(window_resources) > 1:
            raise GuidedTeachingActuationContextError("GTP4_WINDOW_BINDING_AMBIGUOUS", str(len(window_resources)))
        window_binding: WindowBindingResource | None = None
        if window_resources:
            try:
                window_binding = WindowBindingResource.from_blueprint_resource(window_resources[0])
            except CaptureSourceContractError as exc:
                raise GuidedTeachingActuationContextError("GTP4_WINDOW_BINDING_INVALID", str(exc)) from exc

        readiness = self._output_catalog.preflight_transport_value(output_resources[0].value).to_dict()
        if not bool(readiness.get("resource_ready", False)):
            codes = [str(item.get("code", "") or "") for item in list(readiness.get("diagnostics", []) or []) if isinstance(item, Mapping)]
            raise GuidedTeachingActuationContextError(
                "GTP4_OUTPUT_TRANSPORT_PREFLIGHT_BLOCKED", ",".join(code for code in codes if code)
            )
        return seed, output, window_binding, readiness

    def _window_context(
        self,
        *,
        readiness: Mapping[str, Any],
        window_binding: WindowBindingResource | None,
        expected_window_profile_id: str,
        execution_mode: str,
    ) -> dict[str, Any]:
        requirements = {str(item or "").strip() for item in list(readiness.get("runtime_requirements", []) or [])}
        exact_required = execution_mode != APPLICATION_MODE_DRY_RUN and "fresh_exact_window_target" in requirements
        if not exact_required:
            return {
                "exact_window_target_required": False,
                "window_target_profile_id": "",
                "window_target_profile_content_hash": "",
                "window_binding_id": window_binding.binding_id if window_binding is not None else "",
                "window_binding_resource_revision": window_binding.resource_revision if window_binding is not None else "",
                "window_target_verified_at_bind": False,
            }
        if window_binding is None:
            raise GuidedTeachingActuationContextError("GTP4_EXACT_WINDOW_OUTPUT_REQUIRES_SEED_WINDOW_BINDING")
        if self._window_target_snapshot is None:
            raise GuidedTeachingActuationContextError("GTP4_PRODUCT_WINDOW_TARGET_AUTHORITY_UNAVAILABLE")
        expected_profile = _text(
            expected_window_profile_id,
            code="GTP4_EXPECTED_WINDOW_PROFILE_ID_REQUIRED",
            allow_empty=False,
            max_chars=1024,
        )
        try:
            target = _mapping(self._window_target_snapshot())
        except Exception as exc:
            raise GuidedTeachingActuationContextError("GTP4_PRODUCT_WINDOW_TARGET_SNAPSHOT_FAILED", type(exc).__name__) from exc
        if str(target.get("status", "") or "") != "BOUND_RESOLVED":
            raise GuidedTeachingActuationContextError(
                "GTP4_PRODUCT_WINDOW_TARGET_NOT_RESOLVED", str(target.get("status", "") or "")
            )
        active_profile_id = str(target.get("active_profile_id", "") or "").strip()
        if active_profile_id != expected_profile:
            raise GuidedTeachingActuationContextError(
                "GTP4_EXPECTED_WINDOW_PROFILE_MISMATCH", f"expected={expected_profile} actual={active_profile_id}"
            )
        lease = _mapping(target.get("runtime_lease"))
        if not lease or not _window_binding_matches_runtime(window_binding, lease):
            raise GuidedTeachingActuationContextError("GTP4_SEED_WINDOW_BINDING_DOES_NOT_MATCH_ACTIVE_PRODUCT_TARGET")
        profile = _mapping(target.get("active_profile"))
        return {
            "exact_window_target_required": True,
            "window_target_profile_id": active_profile_id,
            "window_target_profile_content_hash": str(profile.get("content_hash", "") or ""),
            "window_target_binding_generation": int(target.get("binding_generation", 0) or 0),
            "window_target_window_generation_at_bind": int(target.get("window_generation", 0) or 0),
            "window_binding_id": window_binding.binding_id,
            "window_binding_resource_revision": window_binding.resource_revision,
            "window_target_verified_at_bind": True,
        }

    def bind(
        self,
        *,
        session_id: str,
        seed_blueprint_path: str | Path,
        execution_mode: str,
        expected_window_profile_id: str = "",
        expected_context_revision: int | None = None,
    ) -> dict[str, Any]:
        session = self._require_session(session_id)
        mode = _text(execution_mode, code="GTP4_EXECUTION_MODE_REQUIRED", allow_empty=False, max_chars=128).lower()
        if mode not in SUPPORTED_TEACHING_EXECUTION_MODES:
            raise GuidedTeachingActuationContextError("GTP4_EXECUTION_MODE_UNSUPPORTED", mode)
        seed, output, window_binding, readiness = self._load_seed_context(seed_blueprint_path)
        window_context = self._window_context(
            readiness=readiness,
            window_binding=window_binding,
            expected_window_profile_id=expected_window_profile_id,
            execution_mode=mode,
        )

        with self._lock:
            current = self._bindings.get(str(session["session_id"]))
            current_revision = int(current.get("context_revision", 0) or 0) if current else 0
            if expected_context_revision is not None:
                if isinstance(expected_context_revision, bool) or int(expected_context_revision) != current_revision:
                    raise GuidedTeachingActuationContextError(
                        "GTP4_CONTEXT_REVISION_CONFLICT", f"expected={expected_context_revision} actual={current_revision}"
                    )
            revision = current_revision + 1
            semantic = {
                "session_id": str(session["session_id"]),
                "seed_blueprint_path": seed.source_path.as_posix(),
                "seed_blueprint_sha256": seed.source_sha256,
                "execution_mode": mode,
                "output_transport_id": output.transport_id,
                "output_transport_backend_id": output.backend_id,
                "output_transport_resource_revision": output.resource_revision,
                "output_transport_fallback_policy": output.fallback_policy,
                **window_context,
            }
            context_ref = "teaching-actuation-context:" + sha256(_canonical_json(semantic).encode("utf-8")).hexdigest()
            payload = {
                "schema": GUIDED_TEACHING_ACTUATION_CONTEXT_SCHEMA,
                "contract": GUIDED_TEACHING_ACTUATION_CONTEXT_CONTRACT,
                "context_ref": context_ref,
                "context_revision": revision,
                "bound_at_ms": int(self._now_ms()),
                "session_id": str(session["session_id"]),
                "seed_blueprint_path": seed.source_path.as_posix(),
                "seed_blueprint_sha256": seed.source_sha256,
                "seed_resource_provider_types": sorted(seed.provider_map()),
                "execution_mode": mode,
                "execution_mode_profile": teaching_execution_mode_profile(mode),
                "output_transport": {
                    "transport_id": output.transport_id,
                    "backend_id": output.backend_id,
                    "resource_revision": output.resource_revision,
                    "fallback_policy": output.fallback_policy,
                    "source_resource_id": output.source_resource_id,
                },
                "output_transport_readiness_at_bind": deepcopy(readiness),
                "window_context": window_context,
                "automatic_backend_selection": False,
                "silent_fallback": False,
                "runtime_window_lease_persisted": False,
                "operator_confirmation_persisted": False,
                "operator_confirmation_granted": False,
                "operation_dispatch_performed": False,
            }
            payload["content_hash"] = _hash_payload(payload)
            self._bindings[str(session["session_id"])] = payload
            if str(session["session_id"]) in self._order:
                self._order.remove(str(session["session_id"]))
            self._order.append(str(session["session_id"]))
            while len(self._order) > self._max_bindings:
                evicted = self._order.pop(0)
                self._bindings.pop(evicted, None)
        return self.snapshot(session_id=str(session["session_id"]))

    def _revalidate(self, binding: Mapping[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        path = Path(str(binding.get("seed_blueprint_path", "") or ""))
        try:
            actual_sha = sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            return False, "GTP4_BOUND_SEED_BLUEPRINT_UNAVAILABLE", {"detail": type(exc).__name__}
        expected_sha = str(binding.get("seed_blueprint_sha256", "") or "")
        if actual_sha != expected_sha:
            return False, "GTP4_BOUND_SEED_BLUEPRINT_CHANGED", {"actual_sha256": actual_sha}
        try:
            _seed, output, window_binding, readiness = self._load_seed_context(path)
        except GuidedTeachingActuationContextError as exc:
            return False, exc.code, {"detail": exc.detail}
        expected_output = _mapping(binding.get("output_transport"))
        if (
            output.transport_id != str(expected_output.get("transport_id", "") or "")
            or output.backend_id != str(expected_output.get("backend_id", "") or "")
            or output.resource_revision != str(expected_output.get("resource_revision", "") or "")
        ):
            return False, "GTP4_BOUND_OUTPUT_TRANSPORT_IDENTITY_CHANGED", {}
        expected_profile = _mapping(binding.get("execution_mode_profile"))
        canonical_profile = teaching_execution_mode_profile(str(binding.get("execution_mode", "") or ""))
        if expected_profile != canonical_profile:
            return False, "GTP4_BOUND_EXECUTION_MODE_PROFILE_CHANGED", {}
        expected_window = _mapping(binding.get("window_context"))
        if bool(expected_window.get("exact_window_target_required", False)):
            if self._window_target_snapshot is None:
                return False, "GTP4_PRODUCT_WINDOW_TARGET_AUTHORITY_UNAVAILABLE", {}
            try:
                target = _mapping(self._window_target_snapshot())
            except Exception as exc:
                return False, "GTP4_PRODUCT_WINDOW_TARGET_SNAPSHOT_FAILED", {"detail": type(exc).__name__}
            if str(target.get("status", "") or "") != "BOUND_RESOLVED":
                return False, "GTP4_PRODUCT_WINDOW_TARGET_NOT_RESOLVED", {"status": str(target.get("status", "") or "")}
            if str(target.get("active_profile_id", "") or "") != str(expected_window.get("window_target_profile_id", "") or ""):
                return False, "GTP4_BOUND_WINDOW_PROFILE_CHANGED", {
                    "active_profile_id": str(target.get("active_profile_id", "") or "")
                }
            lease = _mapping(target.get("runtime_lease"))
            if window_binding is None or not _window_binding_matches_runtime(window_binding, lease):
                return False, "GTP4_SEED_WINDOW_BINDING_DOES_NOT_MATCH_ACTIVE_PRODUCT_TARGET", {}
        return True, "GTP4_ACTUATION_CONTEXT_READY", {"output_transport_readiness": readiness}

    def snapshot(self, *, session_id: str = "") -> dict[str, Any]:
        session = _text(session_id, allow_empty=True, max_chars=1024)
        with self._lock:
            if not session:
                session = self._order[-1] if self._order else ""
            raw = deepcopy(self._bindings.get(session)) if session else None
        if raw is None:
            return {
                "schema": GUIDED_TEACHING_ACTUATION_CONTEXT_SCHEMA,
                "contract": GUIDED_TEACHING_ACTUATION_CONTEXT_CONTRACT,
                "found": False,
                "session_id": session,
                "status": STATUS_UNBOUND,
                "ready": False,
                "reason": "GTP4_ACTUATION_CONTEXT_NOT_BOUND",
                **self.status(),
            }
        ready, reason, details = self._revalidate(raw)
        result = deepcopy(raw)
        result.update(
            {
                "found": True,
                "status": STATUS_READY if ready else STATUS_STALE,
                "ready": bool(ready),
                "reason": reason,
                "revalidation": details,
                "operation_dispatch_performed": False,
                "runtime_window_lease_persisted": False,
                "operator_confirmation_granted": False,
            }
        )
        result.update({key: value for key, value in self.status().items() if key not in {"binding_count"}})
        result["binding_count"] = self.status()["binding_count"]
        return result

    def clear(self, *, session_id: str, expected_context_revision: int | None = None) -> dict[str, Any]:
        session = _text(session_id, code="GTP4_SESSION_ID_REQUIRED", allow_empty=False, max_chars=1024)
        with self._lock:
            current = self._bindings.get(session)
            if current is None:
                return self.snapshot(session_id=session)
            current_revision = int(current.get("context_revision", 0) or 0)
            if expected_context_revision is not None:
                if isinstance(expected_context_revision, bool) or int(expected_context_revision) != current_revision:
                    raise GuidedTeachingActuationContextError(
                        "GTP4_CONTEXT_REVISION_CONFLICT", f"expected={expected_context_revision} actual={current_revision}"
                    )
            self._bindings.pop(session, None)
            if session in self._order:
                self._order.remove(session)
        return self.snapshot(session_id=session)

    def resolve_for_action(self, *, session_id: str, expected_context_revision: int | None = None) -> dict[str, Any]:
        """Return one revalidated reference-only context for a future GTP5 dispatcher.

        This method grants no execution authority.  GTP5 productization may use
        the exact returned seed path/mode as input to the already-existing GT5
        canonical action service, with separate per-attempt operator confirmation.
        """

        result = self.snapshot(session_id=session_id)
        if not bool(result.get("found", False)):
            raise GuidedTeachingActuationContextError("GTP4_ACTUATION_CONTEXT_NOT_BOUND")
        if expected_context_revision is not None:
            actual = int(result.get("context_revision", 0) or 0)
            if isinstance(expected_context_revision, bool) or int(expected_context_revision) != actual:
                raise GuidedTeachingActuationContextError(
                    "GTP4_CONTEXT_REVISION_CONFLICT", f"expected={expected_context_revision} actual={actual}"
                )
        if result.get("ready") is not True:
            raise GuidedTeachingActuationContextError(str(result.get("reason", "GTP4_ACTUATION_CONTEXT_NOT_READY")))
        return result


__all__ = [
    "GUIDED_TEACHING_ACTUATION_CONTEXT_SCHEMA",
    "GUIDED_TEACHING_ACTUATION_CONTEXT_CONTRACT",
    "TEACHING_EXECUTION_MODE_PROFILES",
    "SUPPORTED_TEACHING_EXECUTION_MODES",
    "teaching_execution_mode_profile",
    "GuidedTeachingActuationContextError",
    "GuidedTeachingActuationContextBindingService",
]
