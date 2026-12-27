from __future__ import annotations

"""Bounded process-isolated host for protocol-neutral external integrations."""

from copy import deepcopy
from dataclasses import dataclass, field
import json
import os
import queue
from pathlib import Path
from tempfile import NamedTemporaryFile
import subprocess
import sys
import threading
import time
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_CONTRACT,
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_INVOCATION_AUTHORITY_CANONICAL_OUTPUT_DISPATCH,
    EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
    EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION,
    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
    EXTERNAL_RESULT_FAILED,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalAuthorityScope,
    ExternalCapabilityAvailability,
    ExternalCapabilityDescriptor,
    ExternalDiscoveryResult,
    ExternalInputRequired,
    ExternalIntegrationContractError,
    ExternalIntegrationHealth,
    ExternalInvocationRequest,
    ExternalInvocationResult,
    ExternalProviderIdentity,
    ExternalResourceDescriptor,
    ExternalTaskHandle,
)
from automation_studio.process_containment import (
    ProcessContainmentLease,
    attach_process_to_parent_lifetime,
)


EXTERNAL_INTEGRATION_REGISTRY_SCHEMA = "external_integration_registry_v0_1"
EXTERNAL_INTEGRATION_REGISTRY_ENV = "AUTOMATION_STUDIO_EXTERNAL_INTEGRATION_REGISTRY"
BOUNDED_EXTERNAL_INTEGRATION_HOST_CONTRACT = (
    "protocol_neutral_host_owned_registry_process_isolated_external_integration_"
    "discovery_is_proposal_policy_admission_exact_invocation_purpose_side_effect_gate_"
    "bounded_timeout_cancel_cleanup_zero_blueprint_runtime_runner_input_shell_memory_authority_v0_2"
)

_READ_ONLY_INVOCATION_PURPOSES = frozenset({
    EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
})
_READ_ONLY_SIDE_EFFECT_CLASSES = frozenset({"OBSERVE"})


class ExternalIntegrationHostError(ValueError):
    pass


@dataclass(frozen=True)
class ExternalCapabilityPolicyRule:
    capability_id: str
    external_name: str
    side_effect_class: str = "OBSERVE"
    allow_invoke: bool = True
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalCapabilityPolicyRule":
        if not isinstance(payload, Mapping):
            raise ExternalIntegrationHostError("EXTERNAL_CAPABILITY_POLICY_NOT_OBJECT")
        allowed = {"capability_id", "external_name", "side_effect_class", "allow_invoke", "description", "input_schema"}
        extra = sorted(set(payload) - allowed)
        if extra:
            raise ExternalIntegrationHostError("EXTERNAL_CAPABILITY_POLICY_ADDITIONAL_FIELD:" + ",".join(extra))
        capability_id = str(payload.get("capability_id", "") or "").strip()
        external_name = str(payload.get("external_name", "") or "").strip()
        side_effect = str(payload.get("side_effect_class", "OBSERVE") or "OBSERVE").strip().upper()
        allow_invoke = payload.get("allow_invoke", True)
        if not capability_id or not external_name:
            raise ExternalIntegrationHostError("EXTERNAL_CAPABILITY_POLICY_IDENTITY_INVALID")
        if type(allow_invoke) is not bool:
            raise ExternalIntegrationHostError("EXTERNAL_CAPABILITY_POLICY_ALLOW_INVOKE_INVALID")
        if "description" not in payload and "input_schema" not in payload:
            return cls(capability_id, external_name, side_effect, allow_invoke)
        descriptor = ExternalCapabilityDescriptor.from_dict({
            "external_name": external_name,
            "description": payload.get("description", ""),
            "input_schema": payload.get("input_schema", {}),
        })
        return cls(capability_id, external_name, side_effect, allow_invoke, descriptor.description, descriptor.input_schema)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "capability_id": self.capability_id,
            "external_name": self.external_name,
            "side_effect_class": self.side_effect_class,
            "allow_invoke": self.allow_invoke,
        }
        if self.description:
            payload["description"] = self.description
        if self.input_schema:
            payload["input_schema"] = deepcopy(self.input_schema)
        return payload


@dataclass(frozen=True)
class ExternalIntegrationWorkerSpec:
    provider_id: str
    adapter_id: str
    worker_argv: tuple[str, ...]
    endpoint_identity: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    capability_policy: tuple[ExternalCapabilityPolicyRule, ...] = field(default_factory=tuple)
    env_allowlist: tuple[str, ...] = field(default_factory=tuple)
    working_directory: str = ""
    termination_grace_ms: int = 250
    max_output_bytes: int = 1_048_576
    reuse_read_only_worker: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            **vars(self),
            "worker_argv": list(self.worker_argv),
            "settings": deepcopy(self.settings),
            "capability_policy": [rule.to_dict() for rule in self.capability_policy],
            "env_allowlist": list(self.env_allowlist),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalIntegrationWorkerSpec":
        if not isinstance(payload, Mapping):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_SPEC_NOT_OBJECT")
        allowed = {
            "provider_id", "adapter_id", "worker_argv", "endpoint_identity", "settings",
            "capability_policy", "env_allowlist", "working_directory",
            "termination_grace_ms", "max_output_bytes", "reuse_read_only_worker",
        }
        extra = sorted(set(payload) - allowed)
        if extra:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_SPEC_ADDITIONAL_FIELD:" + ",".join(extra))
        provider_id = str(payload.get("provider_id", "") or "").strip()
        adapter_id = str(payload.get("adapter_id", "") or "").strip()
        argv_raw = payload.get("worker_argv")
        if not provider_id:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_PROVIDER_ID_MISSING")
        if not adapter_id:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_ADAPTER_ID_MISSING")
        if not isinstance(argv_raw, list) or not argv_raw or any(not str(v or "").strip() for v in argv_raw):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_ARGV_INVALID")
        settings = payload.get("settings", {})
        if not isinstance(settings, Mapping):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_SETTINGS_INVALID")
        policy_raw = payload.get("capability_policy", [])
        if not isinstance(policy_raw, list):
            raise ExternalIntegrationHostError("EXTERNAL_CAPABILITY_POLICY_INVALID")
        policy = tuple(ExternalCapabilityPolicyRule.from_dict(item) for item in policy_raw)
        capability_ids = [item.capability_id for item in policy]
        external_names = [item.external_name for item in policy]
        if len(capability_ids) != len(set(capability_ids)) or len(external_names) != len(set(external_names)):
            raise ExternalIntegrationHostError("EXTERNAL_CAPABILITY_POLICY_DUPLICATE")
        env_raw = payload.get("env_allowlist", [])
        if not isinstance(env_raw, list):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_ENV_ALLOWLIST_INVALID")
        env_allowlist = tuple(str(item or "").strip() for item in env_raw if str(item or "").strip())
        if len(env_allowlist) != len(set(env_allowlist)):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_ENV_ALLOWLIST_DUPLICATE")
        grace = int(payload.get("termination_grace_ms", 250) or 250)
        if grace < 25 or grace > 5000:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_TERMINATION_GRACE_INVALID")
        max_output = int(payload.get("max_output_bytes", 1_048_576) or 1_048_576)
        if max_output < 4096 or max_output > 16 * 1024 * 1024:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_MAX_OUTPUT_INVALID")
        reuse = payload.get("reuse_read_only_worker", False)
        if type(reuse) is not bool:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REUSE_INVALID")
        return cls(
            provider_id=provider_id,
            adapter_id=adapter_id,
            worker_argv=tuple(str(v) for v in argv_raw),
            endpoint_identity=str(payload.get("endpoint_identity", "") or ""),
            settings=deepcopy(dict(settings)),
            capability_policy=policy,
            env_allowlist=env_allowlist,
            working_directory=str(payload.get("working_directory", "") or ""),
            termination_grace_ms=grace,
            max_output_bytes=max_output,
            reuse_read_only_worker=reuse,
        )

    def expanded_argv(self, *, project_root: Path) -> tuple[str, ...]:
        replacements = {"{python}": sys.executable, "{project_root}": str(project_root)}
        result: list[str] = []
        for raw in self.worker_argv:
            value = str(raw)
            for token, replacement in replacements.items():
                value = value.replace(token, replacement)
            result.append(value)
        return tuple(result)

    def expanded_working_directory(self, *, project_root: Path) -> str:
        raw = str(self.working_directory or "").strip()
        if not raw:
            return str(project_root)
        return str(Path(raw.replace("{project_root}", str(project_root))).expanduser())

    def policy_by_capability_id(self) -> dict[str, ExternalCapabilityPolicyRule]:
        return {item.capability_id: item for item in self.capability_policy}

    def policy_by_external_name(self) -> dict[str, ExternalCapabilityPolicyRule]:
        return {item.external_name: item for item in self.capability_policy}


@dataclass
class _ActiveWorker:
    request_id: str
    run_id: str
    spec: ExternalIntegrationWorkerSpec
    process: subprocess.Popen[bytes]
    started_monotonic: float
    containment: ProcessContainmentLease | None = None
    cancel_reason: str = ""
    io_lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass(frozen=True)
class _WorkerOutcome:
    payload: dict[str, Any] | None
    elapsed_ms: int
    timed_out: bool
    exception: Exception | None
    cancelled_reason: str = ""


class BoundedExternalIntegrationHost:
    """Protocol-neutral detachable worker host.

    The server/adapter may *describe* capabilities.  Only exact host-owned
    capability policy rules can admit an external name for invocation.  The
    worker never gains execution authority by advertising a tool or resource.
    """

    contract = BOUNDED_EXTERNAL_INTEGRATION_HOST_CONTRACT

    def __init__(
        self,
        specs: Iterable[ExternalIntegrationWorkerSpec] = (),
        *,
        project_root: str | Path | None = None,
        registry_error: str = "",
    ) -> None:
        self._project_root = Path(project_root or Path(__file__).resolve().parents[1]).resolve()
        self._specs: dict[str, ExternalIntegrationWorkerSpec] = {}
        for spec in specs:
            if spec.reuse_read_only_worker and (
                not spec.capability_policy
                or any(rule.side_effect_class.upper() != "OBSERVE" for rule in spec.capability_policy)
            ):
                raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REUSE_READ_ONLY_REQUIRED")
            if spec.provider_id in self._specs:
                raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REGISTRY_DUPLICATE:" + spec.provider_id)
            self._specs[spec.provider_id] = spec
        self._lock = threading.RLock()
        self._active: dict[str, _ActiveWorker] = {}
        self._reused: dict[tuple[str, str], _ActiveWorker] = {}
        self._counters = {
            "started": 0,
            "reused": 0,
            "completed": 0,
            "timed_out": 0,
            "cancelled": 0,
            "terminated": 0,
            "killed": 0,
            "worker_failures": 0,
            "protocol_failures": 0,
            "policy_rejections": 0,
            "purpose_rejections": 0,
        }
        self._last_error = str(registry_error or "")
        self._registry_blocked = bool(registry_error)

    @classmethod
    def from_registry_dict(
        cls, payload: Mapping[str, Any], *, project_root: str | Path | None = None
    ) -> "BoundedExternalIntegrationHost":
        if not isinstance(payload, Mapping):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REGISTRY_NOT_OBJECT")
        allowed = {"schema", "providers"}
        extra = sorted(set(payload) - allowed)
        if extra:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REGISTRY_ADDITIONAL_FIELD:" + ",".join(extra))
        if str(payload.get("schema", "") or "") != EXTERNAL_INTEGRATION_REGISTRY_SCHEMA:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REGISTRY_SCHEMA_INVALID")
        providers = payload.get("providers", [])
        if not isinstance(providers, list):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REGISTRY_PROVIDERS_INVALID")
        return cls(
            (ExternalIntegrationWorkerSpec.from_dict(item) for item in providers),
            project_root=project_root,
        )

    @classmethod
    def from_registry_file(
        cls, path: str | Path, *, project_root: str | Path | None = None
    ) -> "BoundedExternalIntegrationHost":
        payload = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        return cls.from_registry_dict(payload, project_root=project_root)

    def worker_specs(self) -> tuple[ExternalIntegrationWorkerSpec, ...]:
        return tuple(deepcopy(spec) for spec in self._specs.values())

    def _sanitized_environment(self, spec: ExternalIntegrationWorkerSpec) -> dict[str, str]:
        base_names = {
            "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR",
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL",
            "SSL_CERT_FILE", "SSL_CERT_DIR",
        }
        names = base_names | set(spec.env_allowlist)
        env = {name: value for name in names if (value := os.environ.get(name)) is not None}
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["AUTOMATION_STUDIO_EXTERNAL_INTEGRATION_CHILD"] = "1"
        return env

    def _terminate_worker(self, active: _ActiveWorker, *, reason: str) -> None:
        active.cancel_reason = active.cancel_reason or str(reason)
        process = active.process
        if process.poll() is not None:
            return
        try:
            process.terminate()
            with self._lock:
                self._counters["terminated"] += 1
        except Exception:
            pass
        try:
            process.wait(timeout=max(0.025, active.spec.termination_grace_ms / 1000.0))
            return
        except Exception:
            pass
        if process.poll() is None:
            try:
                process.kill()
                with self._lock:
                    self._counters["killed"] += 1
            except Exception:
                pass
            try:
                process.wait(timeout=1.0)
            except Exception:
                pass

    @staticmethod
    def _validate_worker_payload(
        payload: Any,
        *,
        spec: ExternalIntegrationWorkerSpec,
        request_id: str,
        operation: str,
    ) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_RESULT_NOT_OBJECT")
        allowed = {
            "schema", "ok", "provider_id", "adapter_id", "request_id", "operation",
            "capabilities", "resources", "result", "protocol_metadata", "error_code", "detail",
        }
        extra = sorted(set(payload) - allowed)
        if extra:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_RESULT_ADDITIONAL_FIELD:" + ",".join(extra))
        if str(payload.get("schema", "") or "") != EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA_INVALID")
        if str(payload.get("provider_id", "") or "") != spec.provider_id:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_PROVIDER_MISMATCH")
        if str(payload.get("adapter_id", "") or "") != spec.adapter_id:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_ADAPTER_MISMATCH")
        if str(payload.get("request_id", "") or "") != request_id:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_REQUEST_MISMATCH")
        if str(payload.get("operation", "") or "") != operation:
            raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_OPERATION_MISMATCH")
        return {str(k): deepcopy(v) for k, v in payload.items()}


    def _run_reused_worker(
        self,
        spec: ExternalIntegrationWorkerSpec,
        *,
        request_id: str,
        run_id: str,
        operation: str,
        stdin_bytes: bytes,
        timeout_ms: int,
        started: float,
    ) -> _WorkerOutcome:
        """Reuse one isolated OBSERVE worker per canonical run; no persistent authority."""
        if not run_id:
            return _WorkerOutcome(None, 0, False, ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REUSE_RUN_ID_REQUIRED"))
        key = (run_id, spec.provider_id)
        with self._lock:
            active = self._reused.get(key)
            if active is None or active.process.poll() is not None:
                if active is not None and active.containment is not None:
                    active.containment.close()
                try:
                    process = subprocess.Popen(
                        list(spec.expanded_argv(project_root=self._project_root)),
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        cwd=spec.expanded_working_directory(project_root=self._project_root),
                        env=self._sanitized_environment(spec),
                    )
                    containment = attach_process_to_parent_lifetime(process, required_on_windows=True)
                except Exception as exc:
                    self._counters["worker_failures"] += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    return _WorkerOutcome(None, int((time.monotonic() - started) * 1000), False, exc)
                active = _ActiveWorker(request_id, run_id, spec, process, started, containment)
                self._reused[key] = active
                self._counters["started"] += 1
            else:
                self._counters["reused"] += 1
        with active.io_lock:
            with self._lock:
                if self._reused.get(key) is not active or active.process.poll() is not None or active.cancel_reason:
                    return _WorkerOutcome(None, int((time.monotonic() - started) * 1000), False,
                                          ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REUSED_WORKER_UNAVAILABLE"))
                if request_id in self._active:
                    return _WorkerOutcome(None, 0, False, ExternalIntegrationHostError("EXTERNAL_INTEGRATION_DUPLICATE_ACTIVE_REQUEST"))
                active.request_id = request_id
                self._active[request_id] = active
            completed = False
            try:
                if active.process.stdin is None or active.process.stdout is None:
                    raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REUSED_WORKER_PIPE_MISSING")
                active.process.stdin.write(stdin_bytes + b"\n")
                active.process.stdin.flush()
                response_queue: queue.Queue[tuple[bytes, Exception | None]] = queue.Queue(maxsize=1)

                def read_reply() -> None:
                    try:
                        response_queue.put((active.process.stdout.readline(spec.max_output_bytes + 2), None))
                    except Exception as exc:
                        response_queue.put((b"", exc))

                threading.Thread(target=read_reply, daemon=True).start()
                reply, read_error = response_queue.get(timeout=max(0.001, timeout_ms / 1000.0))
                if read_error is not None:
                    raise read_error
                if not reply:
                    raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REUSED_WORKER_EXIT")
                if len(reply) > spec.max_output_bytes:
                    raise ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_OUTPUT_TOO_LARGE")
                payload = self._validate_worker_payload(
                    json.loads(reply.decode("utf-8")), spec=spec, request_id=request_id, operation=operation,
                )
                if active.cancel_reason:
                    return _WorkerOutcome(None, int((time.monotonic() - started) * 1000),
                                          False, None, active.cancel_reason)
                with self._lock:
                    self._counters["completed"] += 1
                completed = True
                return _WorkerOutcome(payload, int((time.monotonic() - started) * 1000), False, None)
            except queue.Empty:
                with self._lock:
                    self._counters["timed_out"] += 1
                return _WorkerOutcome(None, int((time.monotonic() - started) * 1000), True, None)
            except Exception as exc:
                with self._lock:
                    self._counters["worker_failures"] += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                if active.cancel_reason:
                    return _WorkerOutcome(None, int((time.monotonic() - started) * 1000),
                                          False, None, active.cancel_reason)
                return _WorkerOutcome(None, int((time.monotonic() - started) * 1000), False, exc)
            finally:
                with self._lock:
                    self._active.pop(request_id, None)
                    if not completed and self._reused.get(key) is active:
                        self._reused.pop(key, None)
                if not completed:
                    self._terminate_worker(active, reason="external_integration_reused_worker_failure")
                    if active.containment is not None:
                        active.containment.close()

    def _run_worker(
        self,
        spec: ExternalIntegrationWorkerSpec,
        *,
        request_id: str,
        run_id: str,
        operation: str,
        operation_payload: Mapping[str, Any],
        timeout_ms: int,
    ) -> _WorkerOutcome:
        started = time.monotonic()
        timeout_ms = int(timeout_ms or 0)
        if timeout_ms < 1 or timeout_ms > 120_000:
            return _WorkerOutcome(None, 0, False, ExternalIntegrationHostError("EXTERNAL_INTEGRATION_TIMEOUT_INVALID"))
        if not request_id:
            return _WorkerOutcome(None, 0, False, ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REQUEST_ID_MISSING"))
        authority = ExternalAuthorityScope.zero()
        envelope = {
            "schema": EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
            "contract": EXTERNAL_INTEGRATION_CONTRACT,
            "provider_id": spec.provider_id,
            "adapter_id": spec.adapter_id,
            "endpoint_identity": spec.endpoint_identity,
            "request_id": request_id,
            "run_id": run_id,
            "operation": operation,
            "payload": deepcopy(dict(operation_payload)),
            "settings": deepcopy(spec.settings),
            "authority_scope": authority.to_dict(),
        }
        try:
            stdin_bytes = json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError) as exc:
            return _WorkerOutcome(None, 0, False, ExternalIntegrationHostError("EXTERNAL_INTEGRATION_REQUEST_SERIALIZATION_FAILED", str(exc)))
        if spec.reuse_read_only_worker and operation == EXTERNAL_OPERATION_INVOKE and run_id:
            return self._run_reused_worker(
                spec, request_id=request_id, run_id=run_id, operation=operation,
                stdin_bytes=stdin_bytes, timeout_ms=timeout_ms, started=started,
            )
        try:
            process = subprocess.Popen(
                list(spec.expanded_argv(project_root=self._project_root)),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=spec.expanded_working_directory(project_root=self._project_root),
                env=self._sanitized_environment(spec),
            )
            containment = attach_process_to_parent_lifetime(process, required_on_windows=True)
        except Exception as exc:
            elapsed = max(0, int((time.monotonic() - started) * 1000))
            with self._lock:
                self._counters["worker_failures"] += 1
                self._last_error = f"{type(exc).__name__}: {exc}"
            return _WorkerOutcome(None, elapsed, False, exc)
        active = _ActiveWorker(request_id, run_id, spec, process, started, containment)
        with self._lock:
            if request_id in self._active:
                self._terminate_worker(active, reason="duplicate_request_id")
                return _WorkerOutcome(None, 0, False, ExternalIntegrationHostError("EXTERNAL_INTEGRATION_DUPLICATE_ACTIVE_REQUEST"))
            self._active[request_id] = active
            self._counters["started"] += 1
        stdout = b""
        stderr = b""
        timed_out = False
        try:
            try:
                stdout, stderr = process.communicate(input=stdin_bytes, timeout=max(0.001, timeout_ms / 1000.0))
            except subprocess.TimeoutExpired:
                timed_out = True
                self._terminate_worker(active, reason="external_integration_timeout")
                try:
                    stdout, stderr = process.communicate(timeout=1.0)
                except Exception:
                    stdout, stderr = b"", b""
            elapsed = max(0, int((time.monotonic() - started) * 1000))
            if timed_out:
                with self._lock:
                    self._counters["timed_out"] += 1
                return _WorkerOutcome(None, elapsed, True, None)
            if active.cancel_reason:
                with self._lock:
                    self._counters["cancelled"] += 1
                return _WorkerOutcome(None, elapsed, False, None, active.cancel_reason)
            if process.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace")[-2000:]
                error = ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_EXIT", f"rc={process.returncode}; {detail}")
                with self._lock:
                    self._counters["worker_failures"] += 1
                    self._last_error = str(error)
                return _WorkerOutcome(None, elapsed, False, error)
            if len(stdout) > spec.max_output_bytes:
                error = ExternalIntegrationHostError("EXTERNAL_INTEGRATION_WORKER_OUTPUT_TOO_LARGE")
                with self._lock:
                    self._counters["protocol_failures"] += 1
                    self._last_error = str(error)
                return _WorkerOutcome(None, elapsed, False, error)
            try:
                decoded = json.loads(stdout.decode("utf-8"))
                payload = self._validate_worker_payload(decoded, spec=spec, request_id=request_id, operation=operation)
            except Exception as exc:
                error = exc if isinstance(exc, Exception) else ExternalIntegrationHostError("EXTERNAL_INTEGRATION_PROTOCOL_FAILURE")
                with self._lock:
                    self._counters["protocol_failures"] += 1
                    self._last_error = f"{type(error).__name__}: {error}"
                return _WorkerOutcome(None, elapsed, False, error)
            with self._lock:
                self._counters["completed"] += 1
            return _WorkerOutcome(payload, elapsed, False, None)
        finally:
            with self._lock:
                self._active.pop(request_id, None)
            if active.containment is not None:
                try:
                    active.containment.close()
                except Exception:
                    pass

    def discover(self, provider_id: str, *, request_id: str, timeout_ms: int = 5000) -> ExternalDiscoveryResult:
        provider_id = str(provider_id or "").strip()
        spec = None if self._registry_blocked else self._specs.get(provider_id)
        identity = ExternalProviderIdentity(provider_id or "unavailable", spec.adapter_id if spec else "unavailable", spec.endpoint_identity if spec else "")
        if spec is None:
            return ExternalDiscoveryResult(
                request_id=request_id,
                identity=identity,
                capabilities=(), resources=(), availability=(), rejected_external_names=(), protocol_metadata={},
                ok=False, error_code="EXTERNAL_INTEGRATION_PROVIDER_UNAVAILABLE",
                detail=self._last_error or provider_id,
            )
        outcome = self._run_worker(
            spec,
            request_id=request_id,
            run_id="",
            operation=EXTERNAL_OPERATION_DISCOVER,
            operation_payload={},
            timeout_ms=timeout_ms,
        )
        if outcome.timed_out:
            return ExternalDiscoveryResult(request_id, identity, (), (), (), (), {}, False, "EXTERNAL_INTEGRATION_TIMEOUT", "")
        if outcome.cancelled_reason:
            return ExternalDiscoveryResult(request_id, identity, (), (), (), (), {}, False, "EXTERNAL_INTEGRATION_CANCELLED", outcome.cancelled_reason)
        if outcome.exception is not None or outcome.payload is None:
            return ExternalDiscoveryResult(request_id, identity, (), (), (), (), {}, False, "EXTERNAL_INTEGRATION_WORKER_FAILURE", str(outcome.exception or "worker failure"))
        payload = outcome.payload
        if payload.get("ok") is not True:
            return ExternalDiscoveryResult(
                request_id, identity, (), (), (), (),
                deepcopy(payload.get("protocol_metadata", {})) if isinstance(payload.get("protocol_metadata"), Mapping) else {},
                False,
                str(payload.get("error_code", "EXTERNAL_INTEGRATION_DISCOVERY_FAILED") or "EXTERNAL_INTEGRATION_DISCOVERY_FAILED"),
                str(payload.get("detail", "") or ""),
            )
        try:
            capabilities = tuple(ExternalCapabilityDescriptor.from_dict(item) for item in payload.get("capabilities", []))
            resources = tuple(ExternalResourceDescriptor.from_dict(item) for item in payload.get("resources", []))
        except ExternalIntegrationContractError as exc:
            with self._lock:
                self._counters["protocol_failures"] += 1
                self._last_error = str(exc)
            return ExternalDiscoveryResult(request_id, identity, (), (), (), (), {}, False, exc.code, exc.detail)
        policy_by_name = spec.policy_by_external_name()
        availability: list[ExternalCapabilityAvailability] = []
        rejected: list[str] = []
        for descriptor in capabilities:
            rule = policy_by_name.get(descriptor.external_name)
            if rule is None:
                rejected.append(descriptor.external_name)
                with self._lock:
                    self._counters["policy_rejections"] += 1
                continue
            availability.append(
                ExternalCapabilityAvailability(
                    capability_id=rule.capability_id,
                    provider_id=spec.provider_id,
                    adapter_id=spec.adapter_id,
                    external_name=descriptor.external_name,
                    side_effect_class=rule.side_effect_class,
                    policy_admitted=True,
                    invoke_allowed=rule.allow_invoke,
                )
            )
        metadata = payload.get("protocol_metadata", {})
        return ExternalDiscoveryResult(
            request_id=request_id,
            identity=identity,
            capabilities=capabilities,
            resources=resources,
            availability=tuple(availability),
            rejected_external_names=tuple(sorted(set(rejected))),
            protocol_metadata=deepcopy(dict(metadata)) if isinstance(metadata, Mapping) else {},
            ok=True,
        )

    def _purpose_admission_failure(
        self,
        request: ExternalInvocationRequest,
        spec: ExternalIntegrationWorkerSpec,
        rule: ExternalCapabilityPolicyRule,
        *,
        error_code: str,
        detail: str,
    ) -> ExternalInvocationResult:
        with self._lock:
            self._counters["purpose_rejections"] += 1
        return ExternalInvocationResult(
            request.request_id,
            spec.provider_id,
            spec.adapter_id,
            request.capability_id,
            rule.external_name,
            EXTERNAL_RESULT_FAILED,
            error_code=error_code,
            detail=detail,
        )

    def _admit_invocation_purpose(
        self,
        request: ExternalInvocationRequest,
        spec: ExternalIntegrationWorkerSpec,
        rule: ExternalCapabilityPolicyRule,
    ) -> ExternalInvocationResult | None:
        """Fail closed before worker creation on purpose/side-effect mismatch.

        External capability policy answers *what the provider capability is*.
        ``invocation_purpose`` answers *why this caller is invoking it now*.
        Advisory/read-only callers may only reach explicitly OBSERVE-class
        capabilities and may not smuggle an authority fact.  Side-effecting
        capabilities require the canonical OutputTransport pre-issue admission
        fact and the explicit AUTHORIZED_ACTUATION purpose.
        """

        side_effect_class = str(rule.side_effect_class or "").strip().upper()
        purpose = str(request.invocation_purpose or "").strip().upper()
        authority = request.authority

        if purpose in _READ_ONLY_INVOCATION_PURPOSES:
            if not authority.is_zero:
                return self._purpose_admission_failure(
                    request, spec, rule,
                    error_code="EXTERNAL_INTEGRATION_READ_ONLY_AUTHORITY_FORBIDDEN",
                    detail=purpose,
                )
            if side_effect_class not in _READ_ONLY_SIDE_EFFECT_CLASSES:
                return self._purpose_admission_failure(
                    request, spec, rule,
                    error_code="EXTERNAL_INTEGRATION_SIDE_EFFECT_NOT_ALLOWED_FOR_PURPOSE",
                    detail=f"purpose={purpose}; side_effect_class={side_effect_class or '<empty>'}",
                )
            return None

        if purpose == EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION:
            if authority.authority_class != EXTERNAL_INVOCATION_AUTHORITY_CANONICAL_OUTPUT_DISPATCH:
                return self._purpose_admission_failure(
                    request, spec, rule,
                    error_code="EXTERNAL_INTEGRATION_ACTUATION_ADMISSION_REQUIRED",
                    detail=authority.authority_class,
                )
            if not authority.admitted or not authority.source_schema or not authority.source_contract or not authority.source_ref:
                return self._purpose_admission_failure(
                    request, spec, rule,
                    error_code="EXTERNAL_INTEGRATION_ACTUATION_ADMISSION_INVALID",
                    detail="canonical output-dispatch admission fact is incomplete",
                )
            return None

        return self._purpose_admission_failure(
            request, spec, rule,
            error_code="EXTERNAL_INTEGRATION_INVOCATION_PURPOSE_NOT_ADMITTED",
            detail=purpose,
        )

    def invoke(self, request: ExternalInvocationRequest) -> ExternalInvocationResult:
        spec = None if self._registry_blocked else self._specs.get(request.provider_id)
        if spec is None:
            return ExternalInvocationResult(
                request.request_id, request.provider_id, "unavailable", request.capability_id, "",
                EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_PROVIDER_UNAVAILABLE", detail=self._last_error,
            )
        rule = spec.policy_by_capability_id().get(request.capability_id)
        if rule is None or not rule.allow_invoke:
            with self._lock:
                self._counters["policy_rejections"] += 1
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id,
                "" if rule is None else rule.external_name, EXTERNAL_RESULT_FAILED,
                error_code="EXTERNAL_INTEGRATION_CAPABILITY_NOT_ADMITTED", detail=request.capability_id,
            )
        purpose_rejection = self._admit_invocation_purpose(request, spec, rule)
        if purpose_rejection is not None:
            return purpose_rejection
        worker_payload = {
            "capability_id": rule.capability_id,
            "external_name": rule.external_name,
            "side_effect_class": rule.side_effect_class,
            "arguments": deepcopy(request.arguments),
        }
        outcome = self._run_worker(
            spec,
            request_id=request.request_id,
            run_id=request.run_id,
            operation=EXTERNAL_OPERATION_INVOKE,
            operation_payload=worker_payload,
            timeout_ms=request.timeout_ms,
        )
        if outcome.timed_out:
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_TIMEOUT",
            )
        if outcome.cancelled_reason:
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_CANCELLED", detail=outcome.cancelled_reason,
            )
        if outcome.exception is not None or outcome.payload is None:
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_WORKER_FAILURE", detail=str(outcome.exception or "worker failure"),
            )
        payload = outcome.payload
        if payload.get("ok") is not True:
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                EXTERNAL_RESULT_FAILED,
                error_code=str(payload.get("error_code", "EXTERNAL_INTEGRATION_INVOCATION_FAILED") or "EXTERNAL_INTEGRATION_INVOCATION_FAILED"),
                detail=str(payload.get("detail", "") or ""),
                protocol_metadata=deepcopy(payload.get("protocol_metadata", {})) if isinstance(payload.get("protocol_metadata"), Mapping) else {},
            )
        raw = payload.get("result", {})
        if not isinstance(raw, Mapping):
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_RESULT_INVALID",
            )
        status = str(raw.get("status", EXTERNAL_RESULT_SUCCEEDED) or EXTERNAL_RESULT_SUCCEEDED).upper()
        if status not in {EXTERNAL_RESULT_SUCCEEDED, EXTERNAL_RESULT_FAILED, EXTERNAL_RESULT_INPUT_REQUIRED}:
            return ExternalInvocationResult(
                request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_RESULT_STATUS_INVALID", detail=status,
            )
        content_raw = raw.get("content", [])
        content: tuple[dict[str, Any], ...] = tuple(
            deepcopy(dict(item)) for item in content_raw if isinstance(item, Mapping)
        ) if isinstance(content_raw, list) else ()
        structured = deepcopy(dict(raw.get("structured_content", {}))) if isinstance(raw.get("structured_content"), Mapping) else {}
        input_required = None
        if status == EXTERNAL_RESULT_INPUT_REQUIRED:
            raw_input = raw.get("input_required", {})
            if not isinstance(raw_input, Mapping):
                return ExternalInvocationResult(
                    request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                    EXTERNAL_RESULT_FAILED, error_code="EXTERNAL_INTEGRATION_INPUT_REQUIRED_INVALID",
                )
            input_required = ExternalInputRequired(
                request_id=request.request_id,
                message=str(raw_input.get("message", "") or ""),
                input_schema=deepcopy(dict(raw_input.get("input_schema", {}))) if isinstance(raw_input.get("input_schema"), Mapping) else {},
                continuation_state=str(raw_input.get("continuation_state", "") or ""),
            )
        task_handle = None
        raw_task = raw.get("task_handle")
        if isinstance(raw_task, Mapping):
            try:
                task_handle = ExternalTaskHandle(
                    task_id=str(raw_task.get("task_id", "") or ""),
                    provider_id=spec.provider_id,
                    adapter_id=spec.adapter_id,
                    status=str(raw_task.get("status", "") or ""),
                    opaque_state=str(raw_task.get("opaque_state", "") or ""),
                )
            except ExternalIntegrationContractError as exc:
                return ExternalInvocationResult(
                    request.request_id, spec.provider_id, spec.adapter_id, request.capability_id, rule.external_name,
                    EXTERNAL_RESULT_FAILED, error_code=exc.code, detail=exc.detail,
                )
        return ExternalInvocationResult(
            request_id=request.request_id,
            provider_id=spec.provider_id,
            adapter_id=spec.adapter_id,
            capability_id=request.capability_id,
            external_name=rule.external_name,
            status=status,
            content=content,
            structured_content=structured,
            is_error=bool(raw.get("is_error", False)),
            input_required=input_required,
            task_handle=task_handle,
            error_code=str(raw.get("error_code", "") or ""),
            detail=str(raw.get("detail", "") or ""),
            protocol_metadata=deepcopy(payload.get("protocol_metadata", {})) if isinstance(payload.get("protocol_metadata"), Mapping) else {},
        )

    def provider_policy_catalog(self) -> dict[str, Any]:
        """Return read-only host-owned provider/capability policy for authoring.

        The projection intentionally excludes worker argv, environment and provider
        settings.  It does not start a worker, perform discovery, invoke a
        capability, or grant authority from external metadata.
        """

        with self._lock:
            providers = []
            if not self._registry_blocked:
                for provider_id in sorted(self._specs):
                    spec = self._specs[provider_id]
                    providers.append({
                        "provider_id": spec.provider_id,
                        "adapter_id": spec.adapter_id,
                        "endpoint_identity": spec.endpoint_identity,
                        "capabilities": [
                            item.to_dict() for item in spec.capability_policy
                        ],
                    })
            return {
                "schema": "external_integration_host_policy_catalog_v0_1",
                "contract": BOUNDED_EXTERNAL_INTEGRATION_HOST_CONTRACT,
                "registry_blocked": self._registry_blocked,
                "registered_provider_count": len(providers),
                "providers": providers,
                "host_policy_truth": True,
                "discovery_performed": False,
                "invocation_performed": False,
                "authority_scope": ExternalAuthorityScope.zero().to_dict(),
            }

    def capability_policy_snapshot(self, provider_id: str, capability_id: str) -> dict[str, Any] | None:
        """Return host-owned invocation policy truth for one exact external capability.

        This is read-only policy introspection for OutputTransport preflight. It
        does not perform discovery, invoke the external provider, mutate
        Blueprint/RuntimePlan state, or grant authority from provider-advertised
        metadata.
        """

        provider_id = str(provider_id or "").strip()
        capability_id = str(capability_id or "").strip()
        spec = None if self._registry_blocked else self._specs.get(provider_id)
        if spec is None or not capability_id:
            return None
        rule = spec.policy_by_capability_id().get(capability_id)
        if rule is None:
            return None
        return {
            "provider_id": spec.provider_id,
            "adapter_id": spec.adapter_id,
            "endpoint_identity": spec.endpoint_identity,
            **rule.to_dict(),
            "host_policy_truth": True,
            "discovery_required_for_authority": False,
        }

    def cancel_request(self, request_id: str, *, reason: str = "application_cancel") -> bool:
        with self._lock:
            active = self._active.get(str(request_id or ""))
            if active is not None:
                for key, session in list(self._reused.items()):
                    if session is active:
                        self._reused.pop(key, None)
        if active is None:
            return False
        self._terminate_worker(active, reason=reason)
        if active.containment is not None and active.spec.reuse_read_only_worker:
            active.containment.close()
        return True

    def cancel_run(self, run_id: str, *, reason: str = "application_cancel") -> int:
        run_id = str(run_id or "")
        with self._lock:
            targets = [active for active in self._active.values() if active.run_id == run_id]
            for key, session in list(self._reused.items()):
                if key[0] == run_id:
                    targets.append(session)
                    self._reused.pop(key, None)
        unique = {id(item): item for item in targets}
        for active in unique.values():
            self._terminate_worker(active, reason=reason)
            if active.containment is not None and active.spec.reuse_read_only_worker:
                active.containment.close()
        return len(unique)

    def close(self) -> None:
        with self._lock:
            workers = {id(item): item for item in [*self._active.values(), *self._reused.values()]}
            self._reused.clear()
        for active in workers.values():
            self._terminate_worker(active, reason="external_integration_host_closed")
            if active.containment is not None and active.spec.reuse_read_only_worker:
                active.containment.close()

    def active_worker_count(self, run_id: str | None = None) -> int:
        with self._lock:
            if run_id is None:
                return len(self._active)
            return sum(1 for active in self._active.values() if active.run_id == run_id)

    def active_worker_snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "request_id": active.request_id,
                    "run_id": active.run_id,
                    "provider_id": active.spec.provider_id,
                    "adapter_id": active.spec.adapter_id,
                    "process_id": int(active.process.pid or 0),
                }
                for active in self._active.values()
            ]

    def health(self) -> ExternalIntegrationHealth:
        with self._lock:
            return ExternalIntegrationHealth(
                enabled=bool(self._specs) and not self._registry_blocked,
                registered_provider_count=len(self._specs),
                active_request_count=len(self._active),
                last_error=self._last_error,
                bridge_required_for_core=False,
            )

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            data = {
                "contract": BOUNDED_EXTERNAL_INTEGRATION_HOST_CONTRACT,
                "generic_contract": EXTERNAL_INTEGRATION_CONTRACT,
                "registry_blocked": self._registry_blocked,
                "registered_provider_count": len(self._specs),
                "active_worker_count": len(self._active),
                "reused_worker_count": len(self._reused),
                "active_workers": self.active_worker_snapshot(),
                "last_error": self._last_error,
                **{f"{name}_count": value for name, value in self._counters.items()},
                "process_isolation": True,
                "discovery_is_proposal_not_truth": True,
                "invocation_purpose_admission_before_worker": True,
                "read_only_side_effect_classes": sorted(_READ_ONLY_SIDE_EFFECT_CLASSES),
                "authorized_actuation_requires_canonical_output_dispatch_admission": True,
                "core_capability_truth_mutation": False,
                "blueprint_mutation": False,
                "runtime_plan_generation": False,
                "runner_creation": False,
                "direct_input": False,
                "shell_execution": False,
                "strategy_memory_write": False,
            }
        return data


def default_external_integration_registry_path() -> Path:
    from automation_studio.resident_product_process import default_resident_state_dir

    if os.name == "nt":
        user_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        user_data = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return default_resident_state_dir(cwd=user_data / "AutomationStudio").parent / "external_integration_registry.json"


def external_integration_registry_path() -> Path:
    configured = os.environ.get(EXTERNAL_INTEGRATION_REGISTRY_ENV, "").strip()
    return Path(configured).expanduser() if configured else default_external_integration_registry_path()


def save_external_integration_registry(path: str | Path, specs: Iterable[ExternalIntegrationWorkerSpec]) -> None:
    payload = {"schema": EXTERNAL_INTEGRATION_REGISTRY_SCHEMA, "providers": [spec.to_dict() for spec in specs]}
    BoundedExternalIntegrationHost.from_registry_dict(payload)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(serialized)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def parse_standard_mcp_servers_json(raw_json: str) -> tuple[ExternalIntegrationWorkerSpec, ...]:
    payload = json.loads(raw_json)
    if not isinstance(payload, dict) or not isinstance(payload.get("mcpServers"), dict):
        raise ExternalIntegrationHostError("MCP_SERVERS_OBJECT_REQUIRED")
    specs = []
    for name, entry in payload["mcpServers"].items():
        if not isinstance(entry, dict) or ("url" in entry) == ("command" in entry):
            raise ExternalIntegrationHostError(f"MCP_SERVER_TARGET_INVALID:{name}")
        if "url" in entry:
            url = entry["url"]
            if not isinstance(url, str):
                raise ExternalIntegrationHostError(f"MCP_HTTP_TARGET_NOT_TRUSTED:{name}")
            parsed = urlsplit(url)
            if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                    or not (parsed.scheme == "https" or
                            (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}))):
                raise ExternalIntegrationHostError(f"MCP_HTTP_TARGET_NOT_TRUSTED:{name}")
            settings = {"transport": "streamable_http", "url": url}
        else:
            command, args, env, cwd = entry["command"], entry.get("args", []), entry.get("env", {}), entry.get("cwd", "")
            if (not isinstance(command, str) or not command.strip() or not isinstance(args, list)
                    or not all(isinstance(value, str) for value in args) or not isinstance(env, dict)
                    or not all(isinstance(value, str) for value in env.values()) or not isinstance(cwd, str)):
                raise ExternalIntegrationHostError(f"MCP_STDIO_TARGET_INVALID:{name}")
            settings = {"transport": "stdio", "command": command, "args": args, "env": env, "cwd": cwd}
        specs.append(ExternalIntegrationWorkerSpec.from_dict({
            "provider_id": name, "adapter_id": "mcp_v2_bridge",
            "worker_argv": ["{python}", "{project_root}/integration_workers/mcp_bridge_worker.py"],
            "endpoint_identity": name, "settings": settings,
        }))
    return tuple(specs)


def create_default_bounded_external_integration_host(
    *, project_root: str | Path | None = None
) -> BoundedExternalIntegrationHost:
    path = external_integration_registry_path()
    if not os.environ.get(EXTERNAL_INTEGRATION_REGISTRY_ENV, "").strip() and not path.exists():
        return BoundedExternalIntegrationHost(project_root=project_root)
    try:
        return BoundedExternalIntegrationHost.from_registry_file(path, project_root=project_root)
    except Exception as exc:
        return BoundedExternalIntegrationHost(
            project_root=project_root,
            registry_error=f"{type(exc).__name__}: {exc}",
        )
