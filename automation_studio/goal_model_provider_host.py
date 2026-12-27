from __future__ import annotations

from dataclasses import dataclass, field, replace
from collections import OrderedDict
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Iterable

from automation_studio.process_containment import (
    ProcessContainmentLease,
    attach_process_to_parent_lifetime,
)


GOAL_MODEL_PROVIDER_REGISTRY_SCHEMA = "goal_model_provider_registry_v0_1"
GOAL_MODEL_PROVIDER_WORKER_REQUEST_SCHEMA = "goal_model_provider_worker_request_v0_1"
BOUNDED_GOAL_MODEL_PROVIDER_HOST_CONTRACT = (
    "canonical_host_owned_subprocess_isolated_goal_model_provider_exact_registry_identity_"
    "bounded_timeout_cancel_terminal_cleanup_no_runtime_provider_objects_no_input_no_shell_"
    "no_memory_write_no_blueprint_mutation_v0_1"
)
GOAL_MODEL_PROVIDER_REGISTRY_ENV = "AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY"
MAX_RECENT_PROVIDER_REQUEST_LIFECYCLES = 128
PROVIDER_CONNECTION_HOST_TIMEOUT_MS = 30_000
PROVIDER_CONNECTION_HTTP_TIMEOUT_MS = 25_000


class GoalModelProviderHostError(ValueError):
    pass


@dataclass(frozen=True)
class GoalModelProviderWorkerSpec:
    provider_id: str
    model_id: str
    worker_argv: tuple[str, ...]
    settings: dict[str, Any] = field(default_factory=dict)
    env_allowlist: tuple[str, ...] = field(default_factory=tuple)
    working_directory: str = ""
    termination_grace_ms: int = 250
    max_output_bytes: int = 1_048_576

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GoalModelProviderWorkerSpec":
        if not isinstance(payload, dict):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_SPEC_NOT_OBJECT")
        allowed = {
            "provider_id",
            "model_id",
            "worker_argv",
            "settings",
            "env_allowlist",
            "working_directory",
            "termination_grace_ms",
            "max_output_bytes",
        }
        additional = sorted(set(payload) - allowed)
        if additional:
            raise GoalModelProviderHostError(
                "GOAL_MODEL_PROVIDER_SPEC_ADDITIONAL_FIELD:" + ",".join(additional)
            )
        provider_id = str(payload.get("provider_id", "") or "").strip()
        model_id = str(payload.get("model_id", "") or "").strip()
        argv_raw = payload.get("worker_argv")
        if not provider_id:
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_ID_MISSING")
        if not model_id:
            raise GoalModelProviderHostError("GOAL_MODEL_MODEL_ID_MISSING")
        if not isinstance(argv_raw, list) or not argv_raw or any(not str(item or "").strip() for item in argv_raw):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_WORKER_ARGV_INVALID")
        settings = payload.get("settings", {})
        if not isinstance(settings, dict):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_SETTINGS_INVALID")
        env_allowlist = payload.get("env_allowlist", [])
        if not isinstance(env_allowlist, list):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_ENV_ALLOWLIST_INVALID")
        env_names = tuple(str(item or "").strip() for item in env_allowlist if str(item or "").strip())
        if len(env_names) != len(set(env_names)):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_ENV_ALLOWLIST_DUPLICATE")
        grace = int(payload.get("termination_grace_ms", 250) or 250)
        if grace < 25 or grace > 5000:
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_TERMINATION_GRACE_INVALID")
        max_output = int(payload.get("max_output_bytes", 1_048_576) or 1_048_576)
        if max_output < 4096 or max_output > 16 * 1024 * 1024:
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_MAX_OUTPUT_INVALID")
        return cls(
            provider_id=provider_id,
            model_id=model_id,
            worker_argv=tuple(str(item) for item in argv_raw),
            settings=deepcopy(settings),
            env_allowlist=env_names,
            working_directory=str(payload.get("working_directory", "") or ""),
            termination_grace_ms=grace,
            max_output_bytes=max_output,
        )

    def expanded_argv(self, *, project_root: Path) -> tuple[str, ...]:
        replacements = {
            "{python}": sys.executable,
            "{project_root}": str(project_root),
        }
        result: list[str] = []
        for raw in self.worker_argv:
            value = str(raw)
            for token, replacement in replacements.items():
                value = value.replace(token, replacement)
            result.append(value)
        return tuple(result)

    def expanded_working_directory(self, *, project_root: Path) -> str | None:
        raw = str(self.working_directory or "").strip()
        if not raw:
            return str(project_root)
        raw = raw.replace("{project_root}", str(project_root))
        return str(Path(raw).expanduser())


@dataclass
class _ActiveWorker:
    request_id: str
    run_id: str
    process: subprocess.Popen[bytes]
    started_monotonic: float
    containment: ProcessContainmentLease | None = None
    cancel_reason: str = ""


class BoundedGoalModelProviderProxy:
    """Candidate-only provider proxy backed by one isolated subprocess per request."""

    bounded_provider_host_contract = BOUNDED_GOAL_MODEL_PROVIDER_HOST_CONTRACT

    def __init__(self, host: "BoundedGoalModelProviderHost", spec: GoalModelProviderWorkerSpec) -> None:
        self._host = host
        self._spec = spec

    def __call__(self, request: dict[str, Any]):
        timeout_ms = int(request.get("timeout_ms", 0) or 0)
        result, _elapsed, timed_out, exception = self.invoke_bounded(request, timeout_ms)
        if timed_out:
            raise TimeoutError("bounded provider host timed out")
        if exception is not None:
            raise exception
        return result

    def invoke_bounded(
        self,
        request: dict[str, Any],
        timeout_ms: int,
    ) -> tuple[Any | None, int, bool, Exception | None]:
        return self._host.invoke_bounded(self._spec, request, timeout_ms)


class BoundedGoalModelProviderHost:
    """Host-owned subprocess isolation boundary for external goal-model providers.

    Saved Blueprints can name only ``provider_id`` and ``model_id``. The actual
    executable command and environment exposure come from this host-owned
    registry and are never model outputs or RuntimePlan facts.
    """

    def __init__(
        self,
        specs: Iterable[GoalModelProviderWorkerSpec] = (),
        *,
        project_root: str | Path | None = None,
        registry_error: str = "",
        registry_path: str | Path | None = None,
        credential_store: Any = None,
    ) -> None:
        self._project_root = Path(project_root or Path(__file__).resolve().parents[1]).resolve()
        self._registry_path = (
            str(Path(registry_path).expanduser().resolve(strict=False))
            if registry_path
            else ""
        )
        self._credential_store = credential_store
        # Read-only, process-local /models observations, never registration or
        # execution admission. Restart/reload returns models to unverified.
        self._model_availability: dict[tuple[str, str], dict[str, Any]] = {}
        # Process-local diagnostics identity only.  This proves that multiple
        # advisory adapters share this exact host instance without creating a
        # second provider owner or durable identity.
        self._instance_ref = f"bounded-goal-model-host:{id(self):x}"
        self._specs: dict[tuple[str, str], GoalModelProviderWorkerSpec] = {}
        for spec in specs:
            key = (spec.provider_id, spec.model_id)
            if key in self._specs:
                raise GoalModelProviderHostError(
                    f"GOAL_MODEL_PROVIDER_REGISTRY_DUPLICATE:{spec.provider_id}:{spec.model_id}"
                )
            self._specs[key] = spec
        self._lock = threading.RLock()
        self._active: dict[str, _ActiveWorker] = {}
        # Includes health admission and worker startup, before _active exists.
        self._inflight_invocations = 0
        self._resident_model_release_active = False
        # Bounded process-local request lifecycle evidence.  This does not add a
        # monitor or scheduler; it exposes the exact per-request worker-start fact
        # already owned by this host so advisory callers can distinguish
        # "adapter invoked" from "provider request actually issued".
        self._request_lifecycles: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._counters = {
            "started": 0,
            "completed": 0,
            "timed_out": 0,
            "cancelled": 0,
            "terminated": 0,
            "killed": 0,
            "worker_failures": 0,
            "protocol_failures": 0,
        }
        self._last_error = str(registry_error or "")
        self._registry_blocked = bool(registry_error)

    @classmethod
    def from_registry_dict(
        cls,
        payload: dict[str, Any],
        *,
        project_root: str | Path | None = None,
        registry_path: str | Path | None = None,
    ) -> "BoundedGoalModelProviderHost":
        if not isinstance(payload, dict):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_REGISTRY_NOT_OBJECT")
        allowed = {"schema", "providers"}
        additional = sorted(set(payload) - allowed)
        if additional:
            raise GoalModelProviderHostError(
                "GOAL_MODEL_PROVIDER_REGISTRY_ADDITIONAL_FIELD:" + ",".join(additional)
            )
        if str(payload.get("schema", "") or "") != GOAL_MODEL_PROVIDER_REGISTRY_SCHEMA:
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_REGISTRY_SCHEMA_INVALID")
        providers = payload.get("providers", [])
        if not isinstance(providers, list):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_REGISTRY_PROVIDERS_INVALID")
        return cls(
            [GoalModelProviderWorkerSpec.from_dict(item) for item in providers],
            project_root=project_root,
            registry_path=registry_path,
        )

    @classmethod
    def from_registry_file(
        cls,
        path: str | Path,
        *,
        project_root: str | Path | None = None,
    ) -> "BoundedGoalModelProviderHost":
        source = Path(path).expanduser().resolve()
        payload = json.loads(source.read_text(encoding="utf-8"))
        return cls.from_registry_dict(
            payload,
            project_root=project_root,
            registry_path=source,
        )

    def resolve(self, provider_id: str, model_id: str) -> BoundedGoalModelProviderProxy | None:
        if self._registry_blocked:
            return None
        key = (str(provider_id or "").strip(), str(model_id or "").strip())
        spec = self._specs.get(key)
        if spec is None:
            return None
        return BoundedGoalModelProviderProxy(self, spec)

    def resource_identity(self, provider_id: str, model_id: str) -> dict[str, Any]:
        """Read-only process-local identity for one host-owned model resource."""

        provider = str(provider_id or "").strip()
        model = str(model_id or "").strip()
        registered = bool(
            not self._registry_blocked and (provider, model) in self._specs
        )
        return {
            "schema": "goal_model_provider_resource_identity_v0_1",
            "provider_id": provider,
            "model_id": model,
            "registry_path": self._registry_path,
            "provider_registered": registered,
            "provider_host_kind": "bounded_goal_model_provider_host",
            "provider_host_instance_ref": self._instance_ref,
            "provider_host_owned": True,
            "process_local": True,
            "durable": False,
            "model_execution_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def _local_selection_template(self, provider_id: str) -> GoalModelProviderWorkerSpec:
        # Only the canonical local worker already entrusted by the registry may
        # supply selectable resources. UI/model output never supplies argv/URL.
        with self._lock:
            specs = [s for (p, _), s in self._specs.items() if p == provider_id]
        if self._registry_blocked or not specs:
            raise GoalModelProviderHostError("CA1_MODEL_PROVIDER_UNREGISTERED")
        spec = specs[0]
        expected = self._project_root / "provider_workers" / "ollama_goal_model_worker.py"
        from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
        base = normalize_local_ollama_base_url(spec.settings.get("api_base_url"))
        for item in specs:
            argv = item.expanded_argv(project_root=self._project_root)
            if (len(argv) != 2 or Path(argv[0]).resolve() != Path(sys.executable).resolve()
                    or Path(argv[1]).resolve() != expected.resolve()):
                raise GoalModelProviderHostError("CA1_NONLOCAL_MODEL_WORKER_FORBIDDEN")
            if normalize_local_ollama_base_url(item.settings.get("api_base_url")) != base:
                raise GoalModelProviderHostError("CA1_PROVIDER_ENDPOINT_AMBIGUOUS")
        return spec

    def local_model_catalog(self, provider_id: str) -> list[dict[str, Any]]:
        from automation_studio.integrations.ollama_model_catalog import fetch_local_ollama_model_catalog
        spec = self._local_selection_template(provider_id)
        return [dict(item, provider_id=provider_id) for item in
                fetch_local_ollama_model_catalog(spec.settings.get("api_base_url"))
                if item.get("supports_text") is True and item.get("capabilities_known") is True]

    def local_ollama_endpoint(self, provider_id: str) -> str:
        """Owner-only endpoint identity for adapting another existing local product port."""
        from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
        return normalize_local_ollama_base_url(self._local_selection_template(provider_id).settings.get("api_base_url"))

    def admit_local_model(self, provider_id: str, model_id: str) -> None:
        """Derive one installed identity from an existing trusted registry resource."""
        spec = self._local_selection_template(provider_id)
        if model_id not in {item["model_id"] for item in self.local_model_catalog(provider_id)}:
            raise GoalModelProviderHostError("CA1_MODEL_NOT_INSTALLED_OR_TEXT_CAPABLE")
        self.require_local_model_slot(provider_id, model_id)
        with self._lock:
            if self._active:
                raise GoalModelProviderHostError("CA1_SHARED_MODEL_HOST_BUSY")
            self._specs.setdefault((provider_id, model_id), replace(
                spec, model_id=model_id, settings={**spec.settings, "keep_alive": 0}))

    def require_local_model_slot(self, provider_id: str, model_id: str) -> None:
        from automation_studio.device_health_admission import require_device_health_admission
        from automation_studio.integrations.ollama_model_catalog import require_local_ollama_residency_slot
        spec = self._local_selection_template(provider_id)
        require_device_health_admission(workload="model_materialization", device="cuda")
        require_local_ollama_residency_slot(spec.settings.get("api_base_url"), model_id)

    def local_resident_models(self, provider_id: str) -> dict[str, Any]:
        from automation_studio.integrations.ollama_model_catalog import fetch_local_ollama_resident_models
        spec = self._local_selection_template(provider_id)
        models = fetch_local_ollama_resident_models(spec.settings.get("api_base_url"))
        with self._lock:
            busy = self._inflight_invocations > 0 or bool(self._active) or self._resident_model_release_active
        return {"models":models, "known_host_busy":busy, "external_usage":"UNKNOWN",
                "external_clients_verified_idle":False, "source":"ollama_api_ps"}

    def release_local_resident_model(self, provider_id: str, model_id: str, *, confirmed: bool,
                                      preflight: Any = None) -> dict[str, Any]:
        if confirmed is not True:
            raise GoalModelProviderHostError("OLLAMA_RELEASE_CONFIRMATION_REQUIRED")
        spec = self._local_selection_template(provider_id)
        with self._lock:
            if self._inflight_invocations or self._active:
                raise GoalModelProviderHostError("OLLAMA_RELEASE_KOYORI_INFERENCE_BUSY")
            if self._resident_model_release_active:
                raise GoalModelProviderHostError("OLLAMA_RELEASE_ALREADY_IN_PROGRESS")
            self._resident_model_release_active = True
        try:
            from automation_studio.integrations.ollama_model_catalog import release_local_ollama_resident_model
            return release_local_ollama_resident_model(spec.settings.get("api_base_url"), model_id,
                confirmed=confirmed, preflight=preflight)
        finally:
            with self._lock:
                self._resident_model_release_active = False

    def _record_request_lifecycle(
        self,
        *,
        request_id: str,
        provider_id: str,
        model_id: str,
        issued: bool | None = None,
        completed: bool | None = None,
        timed_out: bool | None = None,
        cancelled: bool | None = None,
        run_id: str = "",
        terminal_status: str = "",
        error_code: str = "",
        elapsed_ms: int | None = None,
    ) -> None:
        request_id = str(request_id or "").strip()
        if not request_id:
            return
        with self._lock:
            record = dict(
                self._request_lifecycles.get(
                    request_id,
                    {
                        "request_id": request_id,
                        "provider_id": str(provider_id or "").strip(),
                        "model_id": str(model_id or "").strip(),
                        "run_id": str(run_id or "").strip(),
                        "issued": False,
                        "completed": False,
                        "timed_out": False,
                        "cancelled": False,
                        "terminal_status": "PRE_ISSUE",
                        "error_code": "",
                        "elapsed_ms": 0,
                        "process_local": True,
                        "durable": False,
                    },
                )
            )
            record["provider_id"] = str(provider_id or "").strip()
            record["model_id"] = str(model_id or "").strip()
            record["run_id"] = str(run_id or record.get("run_id", "") or "").strip()
            if issued is not None:
                record["issued"] = bool(issued)
            if completed is not None:
                record["completed"] = bool(completed)
            if timed_out is not None:
                record["timed_out"] = bool(timed_out)
            if cancelled is not None:
                record["cancelled"] = bool(cancelled)
            if terminal_status:
                record["terminal_status"] = str(terminal_status)
            if error_code:
                record["error_code"] = str(error_code)
            if elapsed_ms is not None:
                record["elapsed_ms"] = max(0, int(elapsed_ms))
            record["process_local"] = True
            record["durable"] = False
            self._request_lifecycles[request_id] = record
            self._request_lifecycles.move_to_end(request_id)
            while len(self._request_lifecycles) > MAX_RECENT_PROVIDER_REQUEST_LIFECYCLES:
                self._request_lifecycles.popitem(last=False)

    def request_lifecycle(self, request_id: str) -> dict[str, Any]:
        """Return bounded process-local issue evidence for one provider request."""

        request_id = str(request_id or "").strip()
        if not request_id:
            return {
                "found": False,
                "request_id": "",
                "issued": False,
                "process_local": True,
                "durable": False,
            }
        with self._lock:
            record = self._request_lifecycles.get(request_id)
            if record is None:
                return {
                    "found": False,
                    "request_id": request_id,
                    "issued": False,
                    "process_local": True,
                    "durable": False,
                }
            self._request_lifecycles.move_to_end(request_id)
            return {"found": True, **deepcopy(record)}

    def _sanitized_environment(self, spec: GoalModelProviderWorkerSpec) -> dict[str, str]:
        base_names = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "TEMP",
            "TMP",
            "TMPDIR",
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "LANG",
            "LC_ALL",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
        }
        from automation_studio.provider_credentials import DEEPSEEK_ENV, DEEPSEEK_PROVIDER, OPENAI_ENV
        names = {name for name in base_names | set(spec.env_allowlist)
                 if name.upper() not in {DEEPSEEK_ENV, OPENAI_ENV}}
        env = {name: value for name in names if (value := os.environ.get(name)) is not None}
        if spec.provider_id == DEEPSEEK_PROVIDER or DEEPSEEK_ENV in spec.env_allowlist:
            endpoint = self._credential_endpoint(spec)
            secret = self._credentials().read(spec.provider_id, endpoint) or os.environ.get(DEEPSEEK_ENV)
            if secret:
                env[DEEPSEEK_ENV] = secret
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_CHILD"] = "1"
        return env

    def _credentials(self):
        if self._credential_store is None:
            from automation_studio.provider_credentials import WindowsProviderCredentialStore
            self._credential_store = WindowsProviderCredentialStore()
        return self._credential_store

    def _credential_endpoint(self, spec):
        from automation_studio.provider_credentials import canonical_credential_endpoint, DEEPSEEK_ENV, DEEPSEEK_PROVIDER
        if self._registry_blocked or self._specs.get((spec.provider_id, spec.model_id)) is not spec:
            raise GoalModelProviderHostError("PROVIDER_CREDENTIAL_IDENTITY_NOT_REGISTERED")
        endpoint = canonical_credential_endpoint(spec.provider_id, spec.settings.get("api_base_url"))
        argv = spec.expanded_argv(project_root=self._project_root)
        expected = self._project_root / "provider_workers/deepseek_goal_model_worker.py"
        if (spec.provider_id != DEEPSEEK_PROVIDER or DEEPSEEK_ENV not in spec.env_allowlist or len(argv) != 2
            or Path(argv[0]).resolve() != Path(sys.executable).resolve()
            or Path(argv[1]).resolve() != expected.resolve()):
            raise GoalModelProviderHostError("PROVIDER_CREDENTIAL_WORKER_NOT_APPROVED")
        return endpoint

    def _registered_spec(self, provider_id, model_id):
        if self._registry_blocked or (provider_id, model_id) not in self._specs:
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_UNREGISTERED")
        return self._specs[(provider_id, model_id)]

    def provider_configuration(self, provider_id, model_id):
        from automation_studio.provider_credentials import DEEPSEEK_PROVIDER, DEEPSEEK_ENV
        spec = self._registered_spec(provider_id, model_id)
        requires_key = provider_id == DEEPSEEK_PROVIDER
        endpoint = self._credential_endpoint(spec) if requires_key else str(spec.settings.get("api_base_url", ""))
        return {"provider_id": provider_id, "model_id": model_id, "endpoint": endpoint,
            "requires_key": requires_key,
            "credential_saved": bool(requires_key and self._credentials().exists(provider_id, endpoint)),
            "environment_configured": bool(requires_key and os.environ.get(DEEPSEEK_ENV))}

    def save_provider_credential(self, provider_id, model_id, secret):
        spec = self._registered_spec(provider_id, model_id)
        self._credentials().save(provider_id, self._credential_endpoint(spec), secret)
        with self._lock:
            self._model_availability = {k: v for k, v in self._model_availability.items() if k[0] != provider_id}

    def delete_provider_credential(self, provider_id, model_id):
        spec = self._registered_spec(provider_id, model_id)
        self._credentials().delete(provider_id, self._credential_endpoint(spec))
        with self._lock:
            self._model_availability = {k: v for k, v in self._model_availability.items() if k[0] != provider_id}

    def test_provider_connection(self, provider_id, model_id):
        import uuid
        spec = self._registered_spec(provider_id, model_id)
        self._credential_endpoint(spec)
        with self._lock:
            self._model_availability = {k: v for k, v in self._model_availability.items() if k[0] != provider_id}
        identity = "provider_connection." + uuid.uuid4().hex
        result, elapsed, timed_out, exception = self.invoke_bounded(spec, {
            "request_id": identity, "run_id": identity, "timeout_ms": PROVIDER_CONNECTION_HTTP_TIMEOUT_MS,
            "provider_id": provider_id, "model_id": model_id,
            "response_schema": {"schema_id": "provider_connection_test_v0_1"}}, PROVIDER_CONNECTION_HOST_TIMEOUT_MS)
        outcome = {"request_id": identity, "elapsed_ms": elapsed,
            "host_budget_ms": PROVIDER_CONNECTION_HOST_TIMEOUT_MS,
            "http_budget_ms": min(PROVIDER_CONNECTION_HTTP_TIMEOUT_MS, int(spec.settings.get("http_timeout_ms", 90000))),
            "diagnostics": self.request_lifecycle(identity).get("connection_diagnostics", {})}
        if timed_out:
            return dict(outcome, ok=False, error_code="PROVIDER_CONNECTION_TIMEOUT")
        if exception is not None:
            return dict(outcome, ok=False, error_code=getattr(exception, "code", str(exception)), detail=str(exception))
        if result.finish_reason == "connection_test_complete":
            data = json.loads(result.detail)
            if data.get("http_status") == 200:
                with self._lock:
                    for (provider, model), item in self._specs.items():
                        if provider == provider_id and item.settings.get("api_base_url") == spec.settings.get("api_base_url"):
                            self._model_availability[(provider, model)] = {
                                "provider_id": provider, "model_id": model,
                                "endpoint": spec.settings["api_base_url"], "source": "api_models_response",
                                "state": "API_AVAILABLE" if model in data["available_model_ids"] else "API_UNAVAILABLE",
                                "checked_at_ms": int(time.time() * 1000), "request_id": identity}
        return dict(outcome, ok=result.ok, error_code=result.error_code, detail=result.detail)

    @staticmethod
    def _provider_result_from_payload(payload: Any):
        from automation_studio.natural_language_goal_adapter import (
            CONSTRAINED_GOAL_MODEL_PROVIDER_RESULT_SCHEMA,
            ConstrainedGoalModelProviderResult,
        )

        if not isinstance(payload, dict):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_WORKER_RESULT_NOT_OBJECT")
        allowed = {
            "schema",
            "ok",
            "provider_id",
            "model_id",
            "request_id",
            "candidate",
            "candidate_count",
            "finish_reason",
            "schema_constrained",
            "tool_call_count",
            "direct_execution",
            "side_effect_performed",
            "error_code",
            "detail",
        }
        additional = sorted(set(payload) - allowed)
        if additional:
            raise GoalModelProviderHostError(
                "GOAL_MODEL_PROVIDER_WORKER_RESULT_ADDITIONAL_FIELD:" + ",".join(additional)
            )
        if str(payload.get("schema", "") or "") != CONSTRAINED_GOAL_MODEL_PROVIDER_RESULT_SCHEMA:
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_WORKER_RESULT_SCHEMA_INVALID")
        candidate = payload.get("candidate", {})
        if not isinstance(candidate, dict):
            raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_WORKER_CANDIDATE_INVALID")
        return ConstrainedGoalModelProviderResult(
            ok=bool(payload.get("ok", False)),
            provider_id=str(payload.get("provider_id", "") or ""),
            model_id=str(payload.get("model_id", "") or ""),
            request_id=str(payload.get("request_id", "") or ""),
            candidate=deepcopy(candidate),
            candidate_count=int(payload.get("candidate_count", 0) or 0),
            finish_reason=str(payload.get("finish_reason", "") or ""),
            schema_constrained=bool(payload.get("schema_constrained", False)),
            tool_call_count=int(payload.get("tool_call_count", 0) or 0),
            direct_execution=bool(payload.get("direct_execution", False)),
            side_effect_performed=bool(payload.get("side_effect_performed", False)),
            error_code=str(payload.get("error_code", "") or ""),
            detail=str(payload.get("detail", "") or ""),
        )

    def _terminate_worker(self, active: _ActiveWorker, *, reason: str) -> None:
        process = active.process
        active.cancel_reason = active.cancel_reason or reason
        if process.poll() is not None:
            return
        try:
            process.terminate()
            with self._lock:
                self._counters["terminated"] += 1
        except Exception:
            pass
        try:
            process.wait(timeout=max(0.025, self._specs_for_active(active).termination_grace_ms / 1000.0))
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

    def _specs_for_active(self, active: _ActiveWorker) -> GoalModelProviderWorkerSpec:
        # Active workers are always created from an exact registry key. This
        # lookup is intentionally detached from the Saved Blueprint request.
        for spec in self._specs.values():
            if active.process.args == list(spec.expanded_argv(project_root=self._project_root)) or active.process.args == tuple(spec.expanded_argv(project_root=self._project_root)):
                return spec
        # Should be unreachable. Use a conservative grace instead of trusting
        # any request-provided value.
        return GoalModelProviderWorkerSpec("internal", "internal", (sys.executable,), termination_grace_ms=250)

    def invoke_bounded(
        self,
        spec: GoalModelProviderWorkerSpec,
        request: dict[str, Any],
        timeout_ms: int,
    ) -> tuple[Any | None, int, bool, Exception | None]:
        # Exclude unload from the entire invocation, including pre-worker gaps.
        with self._lock:
            if self._resident_model_release_active:
                return None, 0, False, GoalModelProviderHostError("OLLAMA_MODEL_RELEASE_IN_PROGRESS")
            self._inflight_invocations += 1
        try:
            return self._invoke_bounded(spec, request, timeout_ms)
        finally:
            with self._lock:
                self._inflight_invocations -= 1

    def _invoke_bounded(
        self, spec: GoalModelProviderWorkerSpec, request: dict[str, Any], timeout_ms: int,
    ) -> tuple[Any | None, int, bool, Exception | None]:
        started = time.monotonic()
        timeout_ms = int(timeout_ms or 0)
        if timeout_ms < 1 or timeout_ms > 120_000:
            return None, 0, False, GoalModelProviderHostError("GOAL_MODEL_PROVIDER_TIMEOUT_INVALID")
        if not isinstance(request, dict):
            return None, 0, False, GoalModelProviderHostError("GOAL_MODEL_PROVIDER_REQUEST_INVALID")
        request_id = str(request.get("request_id", "") or "").strip()
        run_id = str(request.get("run_id", "") or "").strip()
        if not request_id:
            return None, 0, False, GoalModelProviderHostError("GOAL_MODEL_PROVIDER_REQUEST_ID_MISSING")
        if str(request.get("provider_id", "") or "") != spec.provider_id or str(request.get("model_id", "") or "") != spec.model_id:
            return None, 0, False, GoalModelProviderHostError("GOAL_MODEL_PROVIDER_REGISTRY_IDENTITY_MISMATCH")

        self._record_request_lifecycle(
            request_id=request_id,
            provider_id=spec.provider_id,
            model_id=spec.model_id,
            run_id=run_id,
            issued=False,
        )

        connection_test = (spec.provider_id == "provider.deepseek.api" and isinstance(request.get("response_schema"), dict)
            and request["response_schema"].get("schema_id") == "provider_connection_test_v0_1")
        def connection_facts(phase, **facts):
            if connection_test:
                with self._lock:
                    row = self._request_lifecycles[request_id]
                    row["connection_diagnostics"] = dict(row.get("connection_diagnostics", {}), phase=phase, **facts)

        connection_facts("device_health_admission")

        from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
        try:
            require_device_health_admission(workload="brain_invoke")
        except DeviceHealthAdmissionError as exc:
            elapsed = max(0, int((time.monotonic() - started) * 1000))
            connection_facts("device_health_admission", device_health_ms=elapsed)
            self._record_request_lifecycle(
                request_id=request_id,
                provider_id=spec.provider_id,
                model_id=spec.model_id,
                run_id=run_id,
                terminal_status="NOT_ISSUED",
                error_code=type(exc).__name__,
                elapsed_ms=elapsed,
            )
            return None, elapsed, False, exc
        health_elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
        connection_facts("device_health_admission", device_health_ms=health_elapsed_ms)
        if health_elapsed_ms >= timeout_ms:
            self._record_request_lifecycle(
                request_id=request_id,
                provider_id=spec.provider_id,
                model_id=spec.model_id,
                run_id=run_id,
                timed_out=True,
                terminal_status="TIMED_OUT_BEFORE_ISSUE",
                error_code="GOAL_MODEL_PROVIDER_TIMEOUT_BEFORE_ISSUE",
                elapsed_ms=health_elapsed_ms,
            )
            return None, health_elapsed_ms, True, GoalModelProviderHostError("GOAL_MODEL_PROVIDER_TIMEOUT_BEFORE_ISSUE")
        timeout_ms -= health_elapsed_ms

        envelope = {
            "schema": GOAL_MODEL_PROVIDER_WORKER_REQUEST_SCHEMA,
            "provider_id": spec.provider_id,
            "model_id": spec.model_id,
            "request": deepcopy(request),
            "settings": deepcopy(spec.settings),
            "execution_authority": {
                "runtime_provider_objects": False,
                "real_input": False,
                "shell_from_model_output": False,
                "strategy_memory_write": False,
                "blueprint_mutation": False,
            },
        }
        stdin_bytes = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        argv = spec.expanded_argv(project_root=self._project_root)
        try:
            connection_facts("credential_environment")
            environment_started = time.monotonic()
            environment = self._sanitized_environment(spec)
            connection_facts("worker_spawn", credential_environment_ms=round((time.monotonic() - environment_started) * 1000, 2))
            spawn_started = time.monotonic()
            process = subprocess.Popen(
                list(argv),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=spec.expanded_working_directory(project_root=self._project_root),
                env=environment,
            )
            containment = attach_process_to_parent_lifetime(
                process,
                required_on_windows=True,
            )
            connection_facts("worker_wait", worker_spawn_ms=round((time.monotonic() - spawn_started) * 1000, 2))
        except Exception as exc:
            elapsed = max(0, int((time.monotonic() - started) * 1000))
            with self._lock:
                self._counters["worker_failures"] += 1
                self._last_error = f"{type(exc).__name__}: {exc}"
            self._record_request_lifecycle(
                request_id=request_id,
                provider_id=spec.provider_id,
                model_id=spec.model_id,
                run_id=run_id,
                terminal_status="NOT_ISSUED",
                error_code=type(exc).__name__,
                elapsed_ms=elapsed,
            )
            return None, elapsed, False, exc

        self._record_request_lifecycle(
            request_id=request_id,
            provider_id=spec.provider_id,
            model_id=spec.model_id,
            run_id=run_id,
            issued=True,
            terminal_status="ISSUED",
        )
        active = _ActiveWorker(
            request_id=request_id,
            run_id=run_id,
            process=process,
            started_monotonic=started,
            containment=containment,
        )
        # Bind the exact trusted spec to the active instance without exposing it
        # to provider/model output.
        setattr(active, "_trusted_spec", spec)
        with self._lock:
            self._active[request_id] = active
            self._counters["started"] += 1

        stdout = b""
        stderr = b""
        timed_out = False
        try:
            try:
                stdout, stderr = process.communicate(
                    input=stdin_bytes,
                    timeout=max(0.001, timeout_ms / 1000.0),
                )
            except subprocess.TimeoutExpired:
                timed_out = True
                self._terminate_worker_bound(active, spec, reason="provider_timeout")
                try:
                    stdout, stderr = process.communicate(timeout=1.0)
                except Exception:
                    stdout, stderr = b"", b""
            elapsed = max(0, int((time.monotonic() - started) * 1000))
            if connection_test:
                # Only fixed phases and numeric/bool facts from this bounded
                # connection Worker. Never expose arbitrary stderr in timeout UI.
                phases = {"worker_ready", "https_open", "response_read", "response_decode",
                    "models_received", "http_error", "network_error"}
                fields = {"worker_ready_ms", "https_proxy_configured", "http_status",
                    "https_open_ms", "response_read_ms", "network_errno", "network_winerror"}
                for line in stderr.decode("utf8", errors="replace").splitlines():
                    if not line.startswith("DEEPSEEK_CONNECTION "): continue
                    try: fact = json.loads(line.removeprefix("DEEPSEEK_CONNECTION "))
                    except ValueError: continue
                    if not isinstance(fact, dict) or fact.get("phase") not in phases: continue
                    connection_facts("worker_returned" if not timed_out else "host_timeout",
                        worker_phase=fact["phase"], **{k: v for k, v in fact.items()
                            if k in fields and (type(v) in {int, float, bool} or v is None)})
            if timed_out:
                with self._lock:
                    self._counters["timed_out"] += 1
                self._record_request_lifecycle(
                    request_id=request_id,
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    run_id=run_id,
                    timed_out=True,
                    terminal_status="TIMED_OUT",
                    error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_TIMEOUT",
                    elapsed_ms=elapsed,
                )
                return None, elapsed, True, None
            if active.cancel_reason:
                with self._lock:
                    self._counters["cancelled"] += 1
                self._record_request_lifecycle(
                    request_id=request_id,
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    run_id=run_id,
                    cancelled=True,
                    terminal_status="CANCELLED",
                    error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_CANCELLED",
                    elapsed_ms=elapsed,
                )
                from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
                return ConstrainedGoalModelProviderResult(
                    ok=False,
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    request_id=request_id,
                    candidate={},
                    candidate_count=0,
                    finish_reason="cancelled",
                    schema_constrained=True,
                    error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_CANCELLED",
                    detail=active.cancel_reason,
                ), elapsed, False, None
            if process.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace")[-2000:]
                with self._lock:
                    self._counters["worker_failures"] += 1
                    self._last_error = detail
                self._record_request_lifecycle(
                    request_id=request_id,
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    run_id=run_id,
                    terminal_status="FAILED",
                    error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_WORKER_EXIT",
                    elapsed_ms=elapsed,
                )
                from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
                return ConstrainedGoalModelProviderResult(
                    ok=False,
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    request_id=request_id,
                    candidate={},
                    candidate_count=0,
                    finish_reason="worker_exit",
                    schema_constrained=True,
                    error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_WORKER_EXIT",
                    detail=detail or f"worker exited with code {process.returncode}",
                ), elapsed, False, None
            if len(stdout) > spec.max_output_bytes:
                raise GoalModelProviderHostError("GOAL_MODEL_PROVIDER_WORKER_OUTPUT_TOO_LARGE")
            try:
                payload = json.loads(stdout.decode("utf-8"))
                result = self._provider_result_from_payload(payload)
            except Exception as exc:
                with self._lock:
                    self._counters["protocol_failures"] += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                self._record_request_lifecycle(
                    request_id=request_id,
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    run_id=run_id,
                    terminal_status="INVALID_RESULT",
                    error_code=type(exc).__name__,
                    elapsed_ms=elapsed,
                )
                return None, elapsed, False, exc
            with self._lock:
                self._counters["completed"] += 1
            self._record_request_lifecycle(
                request_id=request_id,
                provider_id=spec.provider_id,
                model_id=spec.model_id,
                run_id=run_id,
                completed=True,
                terminal_status="COMPLETED",
                elapsed_ms=elapsed,
            )
            return result, elapsed, False, None
        finally:
            containment = active.containment
            if containment is not None:
                containment.close()
            with self._lock:
                self._active.pop(request_id, None)

    def _terminate_worker_bound(
        self,
        active: _ActiveWorker,
        spec: GoalModelProviderWorkerSpec,
        *,
        reason: str,
    ) -> None:
        process = active.process
        active.cancel_reason = active.cancel_reason or reason
        if process.poll() is not None:
            return
        try:
            process.terminate()
            with self._lock:
                self._counters["terminated"] += 1
        except Exception:
            pass
        try:
            process.wait(timeout=max(0.025, spec.termination_grace_ms / 1000.0))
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

    def cancel_run(self, run_id: str, *, reason: str = "application_cancel") -> int:
        run_id = str(run_id or "").strip()
        with self._lock:
            workers = [item for item in self._active.values() if item.run_id == run_id]
        for active in workers:
            spec = getattr(active, "_trusted_spec")
            active.cancel_reason = reason
            self._terminate_worker_bound(active, spec, reason=reason)
        return len(workers)

    def finalize_run(self, run_id: str) -> dict[str, Any]:
        terminated = self.cancel_run(run_id, reason="run_terminal_cleanup")
        return {
            "schema": "bounded_goal_model_provider_run_finalization_v0_1",
            "contract": BOUNDED_GOAL_MODEL_PROVIDER_HOST_CONTRACT,
            "run_id": str(run_id or ""),
            "terminated_worker_count": int(terminated),
            "active_worker_count": self.active_worker_count(run_id),
            "bounded": True,
            "second_runner": False,
        }

    def active_worker_count(self, run_id: str = "") -> int:
        run_id = str(run_id or "").strip()
        with self._lock:
            if not run_id:
                return len(self._active)
            return sum(1 for item in self._active.values() if item.run_id == run_id)

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": "bounded_goal_model_provider_host_diagnostics_v0_1",
                "contract": BOUNDED_GOAL_MODEL_PROVIDER_HOST_CONTRACT,
                "registered_provider_count": len(self._specs),
                "registry_blocked": bool(self._registry_blocked),
                "registry_error": self._last_error if self._registry_blocked else "",
                "registered_identities": [
                    {"provider_id": key[0], "model_id": key[1]}
                    for key in sorted(self._specs)
                ],
                "model_availability": [deepcopy(value) for key, value in self._model_availability.items()
                    if key in self._specs and self._specs[key].settings.get("api_base_url") == value["endpoint"]],
                "active_worker_count": len(self._active),
                "recent_request_lifecycle_count": len(self._request_lifecycles),
                "started_count": int(self._counters["started"]),
                "completed_count": int(self._counters["completed"]),
                "timeout_count": int(self._counters["timed_out"]),
                "cancelled_count": int(self._counters["cancelled"]),
                "terminated_count": int(self._counters["terminated"]),
                "killed_count": int(self._counters["killed"]),
                "worker_failure_count": int(self._counters["worker_failures"]),
                "protocol_failure_count": int(self._counters["protocol_failures"]),
                "last_error": self._last_error,
                "process_isolation": True,
                "one_process_per_request": True,
                "parent_lifetime_process_containment": sys.platform.startswith("win"),
                "late_result_reentry": False,
                "runtime_provider_objects_exposed": False,
                "direct_execution": False,
                "real_input": False,
                "shell_from_model_output": False,
                "strategy_memory_write": False,
                "blueprint_mutation": False,
                "second_runner": False,
            }


def create_default_bounded_goal_model_provider_host(
    *,
    project_root: str | Path | None = None,
) -> BoundedGoalModelProviderHost:
    registry_path = str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or "").strip()
    if not registry_path:
        return BoundedGoalModelProviderHost(project_root=project_root)
    try:
        return BoundedGoalModelProviderHost.from_registry_file(
            registry_path,
            project_root=project_root,
        )
    except Exception as exc:
        return BoundedGoalModelProviderHost(
            project_root=project_root,
            registry_error=f"{type(exc).__name__}: {exc}",
        )


__all__ = [
    "GOAL_MODEL_PROVIDER_REGISTRY_SCHEMA",
    "GOAL_MODEL_PROVIDER_WORKER_REQUEST_SCHEMA",
    "BOUNDED_GOAL_MODEL_PROVIDER_HOST_CONTRACT",
    "GOAL_MODEL_PROVIDER_REGISTRY_ENV",
    "GoalModelProviderHostError",
    "GoalModelProviderWorkerSpec",
    "BoundedGoalModelProviderProxy",
    "BoundedGoalModelProviderHost",
    "create_default_bounded_goal_model_provider_host",
]
