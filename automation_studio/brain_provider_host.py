from __future__ import annotations

"""BE2 provider-neutral brain host and replaceable provider adapter boundary.

The host consumes an already-built BE1 projection plus its exactly-bound BE0
``BrainTurnRequest``.  Provider executables are selected only from a trusted local
registry and receive a detached, bounded provider view.  Provider output is parsed
through the sealed BE0 validator and can therefore become only an unadmitted brain
intent candidate.

This module intentionally owns no cognitive session scheduler, no RuntimePlan/Runner
path, no InputService, no truth-store writes, no capability admission, and no
LAN/public/NC1 trust.  A provider is a reasoning resource, not body authority.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Iterable, Mapping

from automation_studio.brain_context_projection import (
    BrainContextProjection,
    validate_projection_request_binding,
)
from automation_studio.brain_embodiment_contract import (
    BRAIN_INTENT_KINDS,
    BRAIN_INTENT_CANDIDATE_SCHEMA,
    BRAIN_PROVIDER_CANDIDATE_SCHEMA,
    BrainAuthorityFence,
    BrainTurnRequest,
    BrainTurnResponse,
    validate_brain_provider_candidate,
)
from automation_studio.brain_capability_invocation_mediation import BRAIN_CAPABILITY_CARD_SCHEMA
from automation_studio.brain_sensory_attachment import (
    SENSORY_ATTACHMENT_KINDS,
    BrainSensoryAttachmentError,
    BrainSensoryAttachmentRepository,
    BrainSensoryProviderMaterialization,
    build_attachment_manifest,
    materialize_attachment_manifest,
    provider_capability_supports_manifest,
)
from automation_studio.process_containment import (
    ProcessContainmentLease,
    attach_process_to_parent_lifetime,
)


BRAIN_PROVIDER_HOST_CONTRACT = (
    "provider_neutral_trusted_registry_exact_identity_subprocess_adapter_consumes_exact_be1_projection_"
    "and_be0_request_bounded_timeout_cancel_strict_protocol_no_fallback_returns_only_be0_validated_"
    "unadmitted_candidate_exact_current_context_grounding_ref_index_no_scheduler_runtimeplan_runner_input_memory_scene_capability_trust_or_lan_public_authority_v0_2"
)
BRAIN_PROVIDER_REGISTRY_SCHEMA = "brain_provider_registry_v0_1"
BRAIN_PROVIDER_WORKER_REQUEST_SCHEMA = "brain_provider_worker_request_v0_1"
BRAIN_PROVIDER_TURN_INPUT_SCHEMA = "brain_provider_turn_input_v0_1"
BRAIN_PROVIDER_WORKER_RESULT_SCHEMA = "brain_provider_worker_result_v0_1"
BRAIN_PROVIDER_INVOCATION_RESULT_SCHEMA = "brain_provider_invocation_result_v0_1"

NETWORK_SCOPES = frozenset({"NONE", "LOOPBACK_ONLY", "OFFICIAL_HTTPS"})
MAX_TIMEOUT_MS = 120_000
DEFAULT_MAX_INPUT_BYTES = 512 * 1024
DEFAULT_MAX_OUTPUT_BYTES = 1 * 1024 * 1024
MAX_PROVIDER_INPUT_BYTES = 16 * 1024 * 1024
MAX_ERROR_DETAIL_CHARS = 2_000


class BrainProviderHostError(ValueError):
    pass


def _text(value: Any, *, code: str, limit: int = 512, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit:
        raise BrainProviderHostError(code)
    return result


def _strict_mapping(value: Any, *, allowed: set[str], required: set[str], code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise BrainProviderHostError(f"{code}_OBJECT_REQUIRED")
    data = dict(value)
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise BrainProviderHostError(f"{code}_ADDITIONAL_FIELD:{','.join(extra)}")
    missing = sorted(str(key) for key in required - set(data))
    if missing:
        raise BrainProviderHostError(f"{code}_FIELD_MISSING:{','.join(missing)}")
    return data


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest_json(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class BrainProviderSpec:
    provider_id: str
    model_id: str
    worker_argv: tuple[str, ...]
    settings: Mapping[str, Any] = field(default_factory=dict)
    env_allowlist: tuple[str, ...] = ()
    working_directory: str = ""
    network_scope: str = "NONE"
    supported_sensory_kinds: tuple[str, ...] = ()
    termination_grace_ms: int = 250
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "BrainProviderSpec":
        data = _strict_mapping(
            payload,
            allowed={
                "provider_id",
                "model_id",
                "worker_argv",
                "settings",
                "env_allowlist",
                "working_directory",
                "network_scope",
                "supported_sensory_kinds",
                "termination_grace_ms",
                "max_input_bytes",
                "max_output_bytes",
            },
            required={"provider_id", "model_id", "worker_argv"},
            code="BE2_PROVIDER_SPEC",
        )
        argv = data["worker_argv"]
        if not isinstance(argv, list) or not argv or any(not str(item or "").strip() for item in argv):
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_ARGV_INVALID")
        settings = data.get("settings", {})
        if not isinstance(settings, Mapping):
            raise BrainProviderHostError("BE2_PROVIDER_SETTINGS_INVALID")
        env_allowlist = data.get("env_allowlist", [])
        if not isinstance(env_allowlist, list):
            raise BrainProviderHostError("BE2_PROVIDER_ENV_ALLOWLIST_INVALID")
        env_names = tuple(str(item).strip() for item in env_allowlist if str(item or "").strip())
        if len(env_names) != len(set(env_names)):
            raise BrainProviderHostError("BE2_PROVIDER_ENV_ALLOWLIST_DUPLICATE")
        network_scope = str(data.get("network_scope", "NONE") or "NONE").strip().upper()
        if network_scope not in NETWORK_SCOPES:
            raise BrainProviderHostError("BE2_PROVIDER_NETWORK_SCOPE_UNSUPPORTED")
        raw_sensory = data.get("supported_sensory_kinds", [])
        if not isinstance(raw_sensory, list):
            raise BrainProviderHostError("BE2_PROVIDER_SENSORY_CAPABILITIES_INVALID")
        sensory: list[str] = []
        for raw in raw_sensory:
            kind = str(raw or "").strip().upper()
            if kind not in SENSORY_ATTACHMENT_KINDS:
                raise BrainProviderHostError("BE2_PROVIDER_SENSORY_CAPABILITY_UNSUPPORTED")
            if kind not in sensory:
                sensory.append(kind)
        grace = int(data.get("termination_grace_ms", 250) or 250)
        max_input = int(data.get("max_input_bytes", DEFAULT_MAX_INPUT_BYTES) or DEFAULT_MAX_INPUT_BYTES)
        max_output = int(data.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES) or DEFAULT_MAX_OUTPUT_BYTES)
        if not 25 <= grace <= 5_000:
            raise BrainProviderHostError("BE2_PROVIDER_TERMINATION_GRACE_INVALID")
        if not 4_096 <= max_input <= MAX_PROVIDER_INPUT_BYTES:
            raise BrainProviderHostError("BE2_PROVIDER_MAX_INPUT_INVALID")
        if not 4_096 <= max_output <= 4 * 1024 * 1024:
            raise BrainProviderHostError("BE2_PROVIDER_MAX_OUTPUT_INVALID")
        return cls(
            provider_id=_text(data["provider_id"], code="BE2_PROVIDER_ID_INVALID"),
            model_id=_text(data["model_id"], code="BE2_MODEL_ID_INVALID"),
            worker_argv=tuple(str(item) for item in argv),
            settings=deepcopy(dict(settings)),
            env_allowlist=env_names,
            working_directory=str(data.get("working_directory", "") or ""),
            network_scope=network_scope,
            supported_sensory_kinds=tuple(sensory),
            termination_grace_ms=grace,
            max_input_bytes=max_input,
            max_output_bytes=max_output,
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


@dataclass(frozen=True, slots=True)
class BrainProviderRegistry:
    specs: tuple[BrainProviderSpec, ...]

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "BrainProviderRegistry":
        data = _strict_mapping(
            payload,
            allowed={"schema", "providers"},
            required={"schema", "providers"},
            code="BE2_PROVIDER_REGISTRY",
        )
        if data["schema"] != BRAIN_PROVIDER_REGISTRY_SCHEMA:
            raise BrainProviderHostError("BE2_PROVIDER_REGISTRY_SCHEMA_INVALID")
        providers = data["providers"]
        if not isinstance(providers, list):
            raise BrainProviderHostError("BE2_PROVIDER_REGISTRY_PROVIDERS_INVALID")
        specs = tuple(BrainProviderSpec.from_dict(item) for item in providers)
        identities = [(item.provider_id, item.model_id) for item in specs]
        if len(identities) != len(set(identities)):
            raise BrainProviderHostError("BE2_PROVIDER_REGISTRY_DUPLICATE_IDENTITY")
        return cls(specs=specs)

    @classmethod
    def from_file(cls, path: str | Path) -> "BrainProviderRegistry":
        payload = json.loads(Path(path).expanduser().resolve().read_text(encoding="utf-8"))
        if not isinstance(payload, Mapping):
            raise BrainProviderHostError("BE2_PROVIDER_REGISTRY_NOT_OBJECT")
        return cls.from_dict(payload)


@dataclass(frozen=True, slots=True)
class BrainProviderInvocationResult:
    request_id: str
    provider_id: str
    model_id: str
    status: str
    elapsed_ms: int
    response: BrainTurnResponse | None
    error_code: str
    detail: str
    schema: str = BRAIN_PROVIDER_INVOCATION_RESULT_SCHEMA
    contract: str = BRAIN_PROVIDER_HOST_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "status": self.status,
            "elapsed_ms": int(self.elapsed_ms),
            "response": self.response.to_dict() if self.response is not None else None,
            "error_code": self.error_code,
            "detail": self.detail,
            "candidate_only": bool(self.response is not None and self.response.intent is not None),
            "local_truth_admitted": False,
            "provider_fallback_used": False,
            "provider_owned_scheduler": False,
            "chain_of_thought_persisted": False,
            "runtime_plan_created": False,
            "runner_dispatched": False,
            "input_authority": False,
            "memory_mutated": False,
            "scene_state_mutated": False,
            "cognitive_state_mutated": False,
            "capability_admitted": False,
            "trust_authority": False,
            "lan_public_network_authority": False,
        }


@dataclass(slots=True)
class _ActiveWorker:
    request_id: str
    session_id: str
    process: subprocess.Popen[bytes]
    spec: BrainProviderSpec
    containment: ProcessContainmentLease | None = None
    cancel_reason: str = ""
    terminal_claimed: bool = False
    deadline_monotonic: float = 0.0


class BrainProviderHost:
    """Trusted registry host for one bounded replaceable brain-provider turn."""

    def __init__(
        self,
        registry: BrainProviderRegistry | Iterable[BrainProviderSpec] = (),
        *,
        project_root: str | Path | None = None,
        registry_error: str = "",
        sensory_attachment_repository: BrainSensoryAttachmentRepository | None = None,
        device_health_service: Any = None,
        credential_store: Any = None,
    ) -> None:
        self._project_root = Path(project_root or Path(__file__).resolve().parents[1]).resolve()
        if isinstance(registry, BrainProviderRegistry):
            specs = registry.specs
        else:
            specs = tuple(registry)
        self._specs: dict[tuple[str, str], BrainProviderSpec] = {}
        for spec in specs:
            if not isinstance(spec, BrainProviderSpec):
                raise BrainProviderHostError("BE2_PROVIDER_SPEC_TYPE_INVALID")
            key = (spec.provider_id, spec.model_id)
            if key in self._specs:
                raise BrainProviderHostError("BE2_PROVIDER_REGISTRY_DUPLICATE_IDENTITY")
            self._specs[key] = spec
        self._registry_error = str(registry_error or "")
        self._registry_blocked = bool(registry_error)
        self._sensory_attachment_repository = sensory_attachment_repository
        self._device_health_service = device_health_service
        self._credential_store = credential_store
        self._lock = threading.RLock()
        self._active: dict[str, _ActiveWorker] = {}
        self._counters = {
            "started": 0,
            "completed": 0,
            "timed_out": 0,
            "cancelled": 0,
            "worker_failed": 0,
            "protocol_failed": 0,
            "validation_failed": 0,
            "ttl_clamped": 0,
        }
        self._last_error = self._registry_error
        # Bounded, diagnostics-only trace of the exact Brain-facing capability
        # choices supplied to provider turns. This records no chain-of-thought and
        # grants no authority; it exists to distinguish projection/grammar wiring
        # failures from model task-progression failures.
        self._visibility_trace: list[dict[str, Any]] = []
        self._visibility_trace_limit = 16

    @classmethod
    def from_registry_dict(
        cls,
        payload: Mapping[str, Any],
        *,
        project_root: str | Path | None = None,
        sensory_attachment_repository: BrainSensoryAttachmentRepository | None = None,
    ) -> "BrainProviderHost":
        return cls(
            BrainProviderRegistry.from_dict(payload),
            project_root=project_root,
            sensory_attachment_repository=sensory_attachment_repository,
        )

    @classmethod
    def from_registry_file(
        cls,
        path: str | Path,
        *,
        project_root: str | Path | None = None,
        sensory_attachment_repository: BrainSensoryAttachmentRepository | None = None,
        device_health_service: Any = None,
        credential_store: Any = None,
    ) -> "BrainProviderHost":
        return cls(
            BrainProviderRegistry.from_file(path),
            project_root=project_root,
            sensory_attachment_repository=sensory_attachment_repository,
            device_health_service=device_health_service,
            credential_store=credential_store,
        )

    def resolve(self, provider_id: str, model_id: str) -> BrainProviderSpec | None:
        if self._registry_blocked:
            return None
        return self._specs.get((str(provider_id or "").strip(), str(model_id or "").strip()))

    def _credential_binding(self, spec: BrainProviderSpec) -> tuple[str, str]:
        from automation_studio.provider_credentials import (
            DEEPSEEK_ENV, OPENAI_COMPATIBLE_CREDENTIALS, canonical_credential_endpoint,
        )

        endpoint = canonical_credential_endpoint(spec.provider_id, spec.settings.get("api_base_url"))
        compatible = OPENAI_COMPATIBLE_CREDENTIALS.get(spec.provider_id)
        env_key, worker = ((compatible[1], "openai_brain_provider_worker.py") if compatible
                           else (DEEPSEEK_ENV, "deepseek_brain_provider_worker.py"))
        argv = spec.expanded_argv(project_root=self._project_root)
        if (self.resolve(spec.provider_id, spec.model_id) is not spec
                or spec.network_scope != "OFFICIAL_HTTPS" or env_key not in spec.env_allowlist
                or len(argv) != 2 or Path(argv[0]).resolve() != Path(sys.executable).resolve()
                or Path(argv[1]).resolve() != (self._project_root / "provider_workers" / worker).resolve()):
            raise BrainProviderHostError("BE2_CREDENTIAL_WORKER_NOT_APPROVED")
        return endpoint, env_key

    def _credentials(self):
        from automation_studio.provider_credentials import WindowsProviderCredentialStore

        if self._credential_store is None:
            self._credential_store = WindowsProviderCredentialStore()
        return self._credential_store

    def provider_configuration(self, provider_id, model_id):
        spec = self.resolve(provider_id, model_id)
        if spec is None:
            raise BrainProviderHostError("BE2_PROVIDER_NOT_REGISTERED")
        requires_key = spec.network_scope == "OFFICIAL_HTTPS"
        endpoint, env = (self._credential_binding(spec) if requires_key else (str(spec.settings.get("api_base_url", "")), ""))
        return {"endpoint": endpoint, "requires_key": requires_key,
                "connection_test_available": requires_key and "IMAGE_FRAME" in spec.supported_sensory_kinds,
                "credential_saved": bool(requires_key and self._credentials().exists(provider_id, endpoint)),
                "environment_configured": bool(env and os.environ.get(env))}

    def save_provider_credential(self, provider_id, model_id, secret):
        config = self.provider_configuration(provider_id, model_id)
        if not config["requires_key"]:
            raise BrainProviderHostError("BE2_PROVIDER_CREDENTIAL_NOT_REQUIRED")
        self._credentials().save(provider_id, config["endpoint"], secret)

    def delete_provider_credential(self, provider_id, model_id):
        config = self.provider_configuration(provider_id, model_id)
        if not config["requires_key"]:
            raise BrainProviderHostError("BE2_PROVIDER_CREDENTIAL_NOT_REQUIRED")
        self._credentials().delete(provider_id, config["endpoint"])

    def _sanitized_environment(self, spec: BrainProviderSpec) -> dict[str, str]:
        base_names = {
            "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR",
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR",
        }
        from automation_studio.provider_credentials import DEEPSEEK_ENV, DEEPSEEK_PROVIDER, OPENAI_COMPATIBLE_CREDENTIALS
        secret_names = {DEEPSEEK_ENV, *(name for _, name in OPENAI_COMPATIBLE_CREDENTIALS.values())}
        names = {name for name in base_names | set(spec.env_allowlist)
                  if name.upper() not in secret_names}
        env = {name: value for name in names if (value := os.environ.get(name)) is not None}
        if spec.network_scope == "OFFICIAL_HTTPS" or spec.provider_id == DEEPSEEK_PROVIDER or DEEPSEEK_ENV in spec.env_allowlist:
            endpoint, env_key = self._credential_binding(spec)
            secret = self._credentials().read(spec.provider_id, endpoint) or os.environ.get(env_key)
            if secret:
                env[env_key] = secret
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["AUTOMATION_STUDIO_BRAIN_PROVIDER_CHILD"] = "1"
        env["AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE"] = spec.network_scope
        return env

    connection_test_description = "测试会向所选模型发送固定短文本，验证认证与模型可用性。"

    def test_provider_connection(self, provider_id, model_id):
        """Test a registered official vision model with fixed text and no attachment."""
        from urllib.error import HTTPError
        from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
        from automation_studio.provider_credentials import DEEPSEEK_PROVIDER, OPENAI_PROVIDER
        from provider_workers.openai_brain_provider_worker import request_completion

        spec = self.resolve(provider_id, model_id)
        if (spec is None or spec.network_scope != "OFFICIAL_HTTPS"
                or "IMAGE_FRAME" not in spec.supported_sensory_kinds):
            raise BrainProviderHostError("BE2_VISION_CONNECTION_TEST_NOT_AVAILABLE")
        endpoint, env_key = self._credential_binding(spec)
        if hasattr(self._device_health_service, "sample_if_due"):
            self._device_health_service.sample_if_due()
        try:
            require_device_health_admission(workload="brain_invoke", health_service=self._device_health_service)
        except DeviceHealthAdmissionError as exc:
            return {"ok": False, "error_code": exc.code}
        key = self._credentials().read(provider_id, endpoint) or os.environ.get(env_key)
        if not key:
            return {"ok": False, "error_code": "BE2_OPENAI_API_KEY_REQUIRED"}
        token_field = "max_completion_tokens" if provider_id == OPENAI_PROVIDER else "max_tokens"
        payload = {"model": model_id, "stream": False, token_field: 32,
                   "messages": [{"role": "user", "content": "Reply with OK."}]}
        if provider_id == DEEPSEEK_PROVIDER:
            payload["thinking"] = {"type": "disabled"}
        try:
            response = request_completion(endpoint, payload, key=key, timeout=12)
            ok = bool(response["choices"])
            return {"ok": ok, "error_code": "" if ok else "BE2_CONNECTION_RESPONSE_INVALID"}
        except HTTPError as exc:
            exc.close()
            return {"ok": False, "error_code": f"BE2_CONNECTION_HTTP_{exc.code}"}
        except (ValueError, TypeError, KeyError, OSError):
            return {"ok": False, "error_code": "BE2_CONNECTION_UNAVAILABLE"}

    @staticmethod
    def _session_argument_facts(context: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """Collect bounded same-session facts from product-owned projections.

        V4.455 prefers the explicit ``resident_brain_session_fact_shelf_v0_1``
        projection reconstructed from authoritative owner ledgers.  Historical
        public result envelopes remain a compatibility fallback for older focused
        tests, but are not the product truth source when a shelf is present.
        """
        shelf_records: list[dict[str, Any]] = []
        legacy_records: list[dict[str, Any]] = []
        shelf_present = False

        def add_record(target: list[dict[str, Any]], fact_kind: str, value: Mapping[str, Any]) -> None:
            if not fact_kind or not isinstance(value, Mapping):
                return
            target.append({
                "fact_kind": str(fact_kind)[:128],
                "scope": "SAME_BE4_SESSION",
                "validity": "CURRENT",
                "value": dict(value),
            })

        for item in context:
            if not isinstance(item, Mapping):
                continue
            payload = item.get("payload")
            if not isinstance(payload, Mapping):
                continue

            if (
                str(item.get("source_schema", "") or "") == "resident_brain_session_fact_shelf_v0_1"
                or str(payload.get("schema", "") or "") == "resident_brain_session_fact_shelf_v0_1"
            ):
                shelf_present = True
                rows = payload.get("facts", [])
                if isinstance(rows, list):
                    for row in rows[:96]:
                        if not isinstance(row, Mapping):
                            continue
                        if str(row.get("scope", "") or "") != "SAME_BE4_SESSION":
                            continue
                        if str(row.get("validity", "CURRENT") or "CURRENT") != "CURRENT":
                            continue
                        value = row.get("value")
                        if not isinstance(value, Mapping):
                            continue
                        shelf_records.append(dict(row))
                continue

            if str(payload.get("schema", "") or "") != "brain_tool_workspace_capability_public_result_v0_1":
                continue
            if payload.get("ok") is not True:
                continue
            output_schema = str(payload.get("output_schema", "") or "")
            output = payload.get("output")
            if not isinstance(output, Mapping):
                continue

            if output_schema == "resident_body_workspace_search_result_v0_1":
                rows = output.get("results", [])
                if isinstance(rows, list):
                    for row in rows[:32]:
                        if isinstance(row, Mapping):
                            ref = str(row.get("resource_ref", "") or "").strip()
                            if ref.startswith("res.src."):
                                add_record(legacy_records, "SESSION_ISSUED_SOURCE_RESOURCE_REF", {"resource_ref": ref})
            elif output_schema == "resident_body_workspace_read_result_v0_1":
                ref = str(output.get("resource_ref", "") or "").strip()
                digest = str(output.get("content_digest", "") or "").strip()
                if ref.startswith("res.src."):
                    add_record(legacy_records, "SESSION_ISSUED_SOURCE_RESOURCE_REF", {"resource_ref": ref})
                if ref.startswith("res.src.") and digest.startswith("sha256:") and len(digest) == 71:
                    add_record(legacy_records, "SOURCE_CONTENT_VERSION", {"resource_ref": ref, "expected_sha256": digest})
            elif output_schema == "resident_body_workspace_registered_task_catalog_search_result_v0_1":
                rows = output.get("matches", [])
                if isinstance(rows, list):
                    for row in rows[:32]:
                        if isinstance(row, Mapping):
                            ref = str(row.get("task_ref", "") or "").strip()
                            if ref:
                                add_record(legacy_records, "SESSION_ISSUED_REGISTERED_TASK_REF", {"task_ref": ref})
            elif output_schema == "resident_body_workspace_registered_task_catalog_expand_result_v0_1":
                task = output.get("task")
                if isinstance(task, Mapping):
                    ref = str(task.get("task_ref", "") or "").strip()
                    if ref:
                        add_record(legacy_records, "SESSION_ISSUED_REGISTERED_TASK_REF", {"task_ref": ref})
            elif output_schema == "resident_body_workspace_registered_task_result_v0_1":
                task_ref = str(output.get("task_ref", "") or "").strip()
                log_ref = str(output.get("log_ref", "") or "").strip()
                if task_ref:
                    add_record(legacy_records, "SESSION_ISSUED_REGISTERED_TASK_REF", {"task_ref": task_ref})
                if log_ref.startswith("res.log."):
                    add_record(legacy_records, "RUN_BOUND_LOG_REF", {"log_ref": log_ref, "task_ref": task_ref})
            elif output_schema == "resident_body_workspace_log_read_result_v0_1":
                log_ref = str(output.get("log_ref", "") or "").strip()
                if log_ref.startswith("res.log."):
                    add_record(legacy_records, "RUN_BOUND_LOG_REF", {"log_ref": log_ref})
            elif output_schema == "resident_body_workspace_guarded_replace_result_v0_1":
                ref = str(output.get("resource_ref", "") or "").strip()
                digest = str(output.get("after_sha256", output.get("actual_sha256", "")) or "").strip()
                if ref.startswith("res.src."):
                    add_record(legacy_records, "SESSION_ISSUED_SOURCE_RESOURCE_REF", {"resource_ref": ref})
                if ref.startswith("res.src.") and digest.startswith("sha256:") and len(digest) == 71:
                    add_record(legacy_records, "SOURCE_CONTENT_VERSION", {"resource_ref": ref, "expected_sha256": digest})

        records = shelf_records if shelf_present else legacy_records
        by_kind: dict[str, list[dict[str, Any]]] = {}
        seen: set[tuple[str, str]] = set()
        for row in records[:128]:
            kind = str(row.get("fact_kind", "") or "").strip()
            value = row.get("value")
            if not kind or not isinstance(value, Mapping):
                continue
            canonical = json.dumps(dict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            key = (kind, canonical)
            if key in seen:
                continue
            seen.add(key)
            by_kind.setdefault(kind, []).append(dict(value))

        resource_refs = sorted({
            str(value.get("resource_ref", "") or "")
            for value in by_kind.get("SESSION_ISSUED_SOURCE_RESOURCE_REF", [])
            if str(value.get("resource_ref", "") or "").startswith("res.src.")
        })[:32]
        task_refs = sorted({
            str(value.get("task_ref", "") or "")
            for value in by_kind.get("SESSION_ISSUED_REGISTERED_TASK_REF", [])
            if str(value.get("task_ref", "") or "")
        })[:32]
        log_refs = sorted({
            str(value.get("log_ref", "") or "")
            for value in by_kind.get("RUN_BOUND_LOG_REF", [])
            if str(value.get("log_ref", "") or "").startswith("res.log.")
        })[:32]
        resource_pairs = []
        for value in by_kind.get("SOURCE_CONTENT_VERSION", [])[:32]:
            ref = str(value.get("resource_ref", "") or "")
            digest = str(value.get("expected_sha256", "") or "")
            if ref.startswith("res.src.") and digest.startswith("sha256:") and len(digest) == 71:
                resource_pairs.append({"resource_ref": ref, "expected_sha256": digest})

        return {
            "shelf_present": shelf_present,
            "facts_by_kind": by_kind,
            "resource_refs": resource_refs,
            "task_refs": task_refs,
            "log_refs": log_refs,
            "resource_hash_pairs": resource_pairs,
        }

    @staticmethod
    def _fact_bind_capability_card(card: Mapping[str, Any], facts: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
        """Bind declared fact prerequisites to exact same-session candidates.

        Product cards in V4.455 carry first-class ``requires`` metadata.  Field-name
        inference is retained only for legacy synthetic cards used by historical
        focused tests.  Correlated source versions are emitted as paired candidates
        and constrained together in the provider-facing schema.
        """
        result = deepcopy(dict(card))
        schema = deepcopy(dict(result.get("argument_schema", {})))
        properties = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
        missing: list[dict[str, Any]] = []
        candidates: dict[str, Any] = {}
        by_kind = facts.get("facts_by_kind", {}) if isinstance(facts.get("facts_by_kind", {}), Mapping) else {}

        raw_requires = result.get("requires")
        requirements: list[dict[str, Any]] = []
        if isinstance(raw_requires, list) and raw_requires:
            requirements = [dict(row) for row in raw_requires[:16] if isinstance(row, Mapping)]
        else:
            # Compatibility-only fallback for pre-V4.455 hand-authored cards.
            required = set(schema.get("required", []) if isinstance(schema.get("required"), list) else [])
            if "resource_ref" in required and "expected_sha256" in required:
                requirements.append({
                    "fact_kind": "SOURCE_CONTENT_VERSION",
                    "relation": "CORRELATED",
                    "argument_bindings": [
                        {"argument_path": "resource_ref", "fact_field": "resource_ref"},
                        {"argument_path": "expected_sha256", "fact_field": "expected_sha256"},
                    ],
                    "discover_via_semantics": ["workspace", "read", "source", "hash"],
                    "detail": "Requires one current source version pair.",
                    "legacy_inferred": True,
                })
            elif "resource_ref" in required:
                requirements.append({
                    "fact_kind": "SESSION_ISSUED_SOURCE_RESOURCE_REF",
                    "relation": "SCALAR",
                    "argument_bindings": [{"argument_path": "resource_ref", "fact_field": "resource_ref"}],
                    "discover_via_semantics": ["workspace", "search", "source", "opaque_resource"],
                    "detail": "Requires a same-session opaque source resource_ref issued by workspace source discovery before this capability is callable.",
                    "legacy_inferred": True,
                })
            if "task_ref" in required:
                requirements.append({
                    "fact_kind": "SESSION_ISSUED_REGISTERED_TASK_REF",
                    "relation": "SCALAR",
                    "argument_bindings": [{"argument_path": "task_ref", "fact_field": "task_ref"}],
                    "discover_via_semantics": ["registered_task", "task", "catalog", "search"],
                    "detail": "Requires an exact same-session task_ref issued by registered-task catalog discovery before this capability is callable.",
                    "legacy_inferred": True,
                })
            if "log_ref" in required:
                requirements.append({
                    "fact_kind": "RUN_BOUND_LOG_REF",
                    "relation": "SCALAR",
                    "argument_bindings": [{"argument_path": "log_ref", "fact_field": "log_ref"}],
                    "discover_via_semantics": ["registered_task", "run", "test", "log"],
                    "detail": "Requires an opaque same-session run-bound log_ref issued by a registered task result before this capability is callable.",
                    "legacy_inferred": True,
                })
            if "tested_resources" in required:
                requirements.append({
                    "fact_kind": "SOURCE_CONTENT_VERSION",
                    "relation": "CORRELATED_SET",
                    "argument_bindings": [
                        {"argument_path": "tested_resources[].resource_ref", "fact_field": "resource_ref"},
                        {"argument_path": "tested_resources[].expected_sha256", "fact_field": "expected_sha256"},
                    ],
                    "discover_via_semantics": ["workspace", "search", "read", "source", "hash"],
                    "detail": "Requires at least one same-session source version pair.",
                    "legacy_inferred": True,
                })

        provider_rows = [dict(row) for row in list(result.get("prerequisite_providers", []) or [])[:16] if isinstance(row, Mapping)]

        def provider_candidates(fact_kind: str) -> list[dict[str, Any]]:
            return [
                dict(row)
                for row in provider_rows
                if str(row.get("provides_fact_kind", "") or "") == fact_kind
            ][:8]

        def mark_missing(requirement: Mapping[str, Any], paths: list[str]) -> None:
            fact_kind = str(requirement.get("fact_kind", "") or "")[:128]
            discover = requirement.get("discover_via_semantics", [])
            if not isinstance(discover, list):
                discover = []
            missing.append({
                "argument_path": paths[0] if len(paths) == 1 else paths,
                "fact_kind": fact_kind,
                "detail": str(requirement.get("detail", "") or "")[:512],
                "discover_via_semantics": [str(tag or "")[:128] for tag in discover[:8]],
                "prerequisite_providers": provider_candidates(fact_kind),
                "provider_count": len(provider_candidates(fact_kind)),
                "backend_auto_planning": False,
            })

        def parse_bindings(requirement: Mapping[str, Any]) -> list[tuple[str, str]]:
            rows = requirement.get("argument_bindings", [])
            if not isinstance(rows, list):
                return []
            result_rows: list[tuple[str, str]] = []
            for row in rows[:8]:
                if not isinstance(row, Mapping):
                    continue
                path = str(row.get("argument_path", "") or "")
                field = str(row.get("fact_field", "") or "")
                if path and field:
                    result_rows.append((path, field))
            return result_rows

        def set_scalar(path: str, values: list[Any], *, expose_candidate: bool = True) -> None:
            if "[]" in path or "." in path:
                return
            if path not in properties:
                return
            prop = deepcopy(dict(properties[path])) if isinstance(properties[path], Mapping) else {"type": "string"}
            prop.pop("pattern", None)
            prop["enum"] = values
            properties[path] = prop
            if expose_candidate:
                candidates[path] = values

        for requirement in requirements:
            fact_kind = str(requirement.get("fact_kind", "") or "")
            relation = str(requirement.get("relation", "SCALAR") or "SCALAR").upper()
            bindings = parse_bindings(requirement)
            paths = [path for path, _ in bindings]
            values = [dict(row) for row in list(by_kind.get(fact_kind, []) or [])[:32] if isinstance(row, Mapping)]
            if not values:
                mark_missing(requirement, paths or [fact_kind])
                continue

            if relation == "SCALAR":
                if len(bindings) != 1:
                    mark_missing(requirement, paths or [fact_kind])
                    continue
                path, field = bindings[0]
                scalar_values = []
                for value in values:
                    candidate = value.get(field)
                    if candidate is not None and candidate not in scalar_values:
                        scalar_values.append(candidate)
                if not scalar_values:
                    mark_missing(requirement, paths or [fact_kind])
                    continue
                set_scalar(path, scalar_values[:32])
                continue

            correlated: list[dict[str, Any]] = []
            for value in values:
                row: dict[str, Any] = {}
                ok = True
                for path, field in bindings:
                    candidate = value.get(field)
                    if candidate is None or candidate == "":
                        ok = False
                        break
                    row[path] = candidate
                if ok and row not in correlated:
                    correlated.append(row)
            correlated = correlated[:32]
            if not correlated:
                mark_missing(requirement, paths or [fact_kind])
                continue

            if relation == "CORRELATED":
                # Project one bounded relation, not two independently reusable candidate
                # lists.  Per-field enums narrow the JSON schema, while the paired
                # allOf/oneOf relation is the only public candidate surface.
                branches: list[dict[str, Any]] = []
                public_pairs: list[dict[str, Any]] = []
                for row in correlated:
                    branch_props: dict[str, Any] = {}
                    public: dict[str, Any] = {}
                    for path, _ in bindings:
                        if "[]" in path or "." in path:
                            continue
                        value = row[path]
                        public[path] = value
                        branch_props[path] = {"const": value}
                    if branch_props:
                        branches.append({"properties": branch_props})
                        public_pairs.append(public)
                if not branches:
                    mark_missing(requirement, paths or [fact_kind])
                    continue
                for path, _ in bindings:
                    if "[]" in path or "." in path or path not in properties:
                        continue
                    union = []
                    for row in correlated:
                        value = row.get(path)
                        if value not in union:
                            union.append(value)
                    set_scalar(path, union, expose_candidate=False)
                schema.setdefault("allOf", []).append({"oneOf": branches})
                candidates["source_version_candidates" if fact_kind == "SOURCE_CONTENT_VERSION" else fact_kind.lower()] = public_pairs
                continue

            if relation == "CORRELATED_SET":
                roots = {path.split("[]", 1)[0] for path, _ in bindings if "[]" in path}
                if len(roots) != 1:
                    mark_missing(requirement, paths or [fact_kind])
                    continue
                root = next(iter(roots))
                array_schema = properties.get(root)
                if not isinstance(array_schema, Mapping):
                    mark_missing(requirement, paths or [fact_kind])
                    continue
                pair_branches: list[dict[str, Any]] = []
                public_pairs: list[dict[str, Any]] = []
                for row in correlated:
                    item_props: dict[str, Any] = {}
                    public: dict[str, Any] = {}
                    for path, _ in bindings:
                        prefix = root + "[]."
                        if not path.startswith(prefix):
                            continue
                        child = path[len(prefix):]
                        value = row[path]
                        item_props[child] = {"type": "string", "enum": [value]}
                        public[child] = value
                    if item_props:
                        pair_branches.append({
                            "type": "object",
                            "properties": item_props,
                            "required": list(item_props),
                            "additionalProperties": False,
                        })
                        public_pairs.append(public)
                if not pair_branches:
                    mark_missing(requirement, paths or [fact_kind])
                    continue
                target = deepcopy(dict(array_schema))
                target["items"] = {"oneOf": pair_branches}
                properties[root] = target
                candidates[root] = public_pairs
                if fact_kind == "SOURCE_CONTENT_VERSION":
                    candidates["source_version_candidates"] = public_pairs
                continue

            mark_missing(requirement, paths or [fact_kind])

        schema["properties"] = dict(properties)
        result["argument_schema"] = schema
        result["argument_fact_candidates"] = candidates
        result["missing_prerequisites"] = missing
        result["invocation_ready"] = not missing
        if isinstance(card.get("requires"), list) and card.get("requires"):
            result["fact_dependency_contract_used"] = True
        return result, not missing

    @staticmethod
    def _request_reasoning_capability_surfaces(context: Iterable[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return invocation-ready and discovered-but-blocked Brain capability cards."""
        context_rows = tuple(context)
        choices: dict[str, dict[str, Any]] = {}

        def bounded_text(value: Any, limit: int) -> str:
            return str(value or "").strip()[:limit]

        def semantic_tags(value: Any) -> list[str]:
            if not isinstance(value, (list, tuple)):
                return []
            result: list[str] = []
            for raw in value[:16]:
                tag = bounded_text(raw, 128)
                if tag and tag not in result:
                    result.append(tag)
            return result

        def add_card(raw: Any) -> None:
            if not isinstance(raw, Mapping):
                return
            handle = str(raw.get("capability_handle", "") or "").strip()
            argument_schema = raw.get("argument_schema")
            if not handle.startswith("body.cap.") or len(handle) > 512:
                return
            if not isinstance(argument_schema, Mapping) or argument_schema.get("type") != "object":
                return
            requires = raw.get("requires", [])
            produces = raw.get("produces", [])
            providers = raw.get("prerequisite_providers", [])
            card = {
                "capability_handle": handle,
                "purpose": bounded_text(raw.get("purpose"), 2_000),
                "capability_family": bounded_text(raw.get("capability_family"), 256),
                "semantic_tags": semantic_tags(raw.get("semantic_tags")),
                "effect_class": bounded_text(raw.get("effect_class"), 128),
                "availability": bounded_text(raw.get("availability"), 128),
                "grounding_mode": bounded_text(raw.get("grounding_mode"), 128),
                "argument_schema": deepcopy(dict(argument_schema)),
            }
            if isinstance(requires, list) and requires:
                card["requires"] = deepcopy(requires[:16])
            if isinstance(produces, list) and produces:
                card["produces"] = deepcopy(produces[:16])
            if isinstance(providers, list) and providers:
                card["prerequisite_providers"] = deepcopy(providers[:16])
            previous = choices.get(handle)
            if previous is not None:
                # The same opaque handle may be seen first as a compact catalog match
                # and later as dependency enrichment (or vice versa).  Invocation
                # identity must remain exact; first-class fact metadata may only add
                # previously absent detail, never contradict it.
                core_keys = (
                    "purpose", "capability_family", "semantic_tags", "effect_class",
                    "availability", "grounding_mode", "argument_schema",
                )
                if any(
                    json.dumps(previous.get(key), sort_keys=True, separators=(",", ":"))
                    != json.dumps(card.get(key), sort_keys=True, separators=(",", ":"))
                    for key in core_keys
                ):
                    raise BrainProviderHostError("BE2_VISIBLE_CAPABILITY_SCHEMA_CONFLICT")
                merged = deepcopy(previous)
                for key in ("requires", "produces", "prerequisite_providers"):
                    incoming = card.get(key)
                    existing = merged.get(key)
                    if incoming:
                        if existing and json.dumps(existing, sort_keys=True, separators=(",", ":")) != json.dumps(incoming, sort_keys=True, separators=(",", ":")):
                            raise BrainProviderHostError("BE2_VISIBLE_CAPABILITY_SCHEMA_CONFLICT")
                        merged[key] = deepcopy(incoming)
                card = merged
            choices[handle] = card
            # On-demand provider disclosure is bounded and explicit: nested producer
            # cards become visible choices, but Koyori never selects/invokes them.
            for provider in list(card.get("prerequisite_providers", []) or [])[:16]:
                add_card(provider)

        for item in context_rows:
            if not isinstance(item, Mapping):
                continue
            payload = item.get("payload")
            if not isinstance(payload, Mapping):
                continue
            if str(item.get("source_schema", "") or "") == BRAIN_CAPABILITY_CARD_SCHEMA:
                add_card(payload)
                continue
            if str(payload.get("schema", "") or "") != "brain_tool_workspace_capability_public_result_v0_1":
                continue
            if str(payload.get("output_schema", "") or "") not in {
                "resident_body_capability_catalog_search_result_v0_1",
                "resident_body_capability_catalog_expand_result_v0_1",
            }:
                continue
            output = payload.get("output")
            if not isinstance(output, Mapping):
                continue
            dependency_details: dict[str, Mapping[str, Any]] = {}
            raw_details = output.get("dependency_cards")
            if isinstance(raw_details, list):
                for detail in raw_details[:32]:
                    if not isinstance(detail, Mapping):
                        continue
                    detail_handle = str(detail.get("capability_handle", "") or "").strip()
                    if detail_handle.startswith("body.cap.") and detail_handle not in dependency_details:
                        dependency_details[detail_handle] = detail
            matches = output.get("matches")
            if isinstance(matches, list):
                for raw in matches[:32]:
                    if not isinstance(raw, Mapping):
                        continue
                    enriched = dict(raw)
                    detail = dependency_details.get(str(raw.get("capability_handle", "") or "").strip())
                    if detail is not None:
                        for key in ("requires", "produces", "prerequisite_providers"):
                            value = detail.get(key)
                            if isinstance(value, list) and value:
                                enriched[key] = deepcopy(value[:16])
                    add_card(enriched)
            add_card(output.get("capability"))

        facts = BrainProviderHost._session_argument_facts(context_rows)
        ready: list[dict[str, Any]] = []
        blocked: list[dict[str, Any]] = []
        for card in choices.values():
            bound, is_ready = BrainProviderHost._fact_bind_capability_card(card, facts)
            (ready if is_ready else blocked).append(bound)

        key = lambda item: (
            str(item.get("capability_family", "")),
            str(item.get("purpose", "")),
            str(item.get("capability_handle", "")),
        )
        return sorted(ready, key=key), sorted(blocked, key=key)

    @staticmethod
    def _visible_request_reasoning_capability_choices(context: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Compatibility helper: return only currently invocation-ready choices."""
        ready, _ = BrainProviderHost._request_reasoning_capability_surfaces(context)
        return ready

    @staticmethod
    def _provider_turn_input(
        projection: BrainContextProjection,
        request: BrainTurnRequest,
        sensory_materializations: tuple[BrainSensoryProviderMaterialization, ...] = (),
    ) -> dict[str, Any]:
        validate_projection_request_binding(projection, request)
        context: list[dict[str, Any]] = []
        if len(projection.selected) != len(request.context_items):
            raise BrainProviderHostError("BE2_PROJECTION_REQUEST_LENGTH_MISMATCH")
        for selected, item in zip(projection.selected, request.context_items):
            source = selected.source
            payload = source.payload
            if source.projection_content_hash != item.content_hash:
                raise BrainProviderHostError("BE2_CONTEXT_CONTENT_HASH_BINDING_MISMATCH")
            context.append(
                {
                    "kind": item.kind,
                    "ref": item.ref,
                    "source_schema": item.source_schema,
                    "content_hash": item.content_hash,
                    "freshness": item.freshness,
                    "summary": item.summary,
                    "created_at_ms": item.created_at_ms,
                    "expires_at_ms": item.expires_at_ms,
                    "provenance_refs": list(item.provenance_refs),
                    "payload": deepcopy(payload),
                }
            )

        visible_capability_choices, blocked_capability_choices = BrainProviderHost._request_reasoning_capability_surfaces(context)

        # Provider-facing grounding refs are an exact index over the *top-level*
        # BE0 request context.  Models must not guess that nested digests, task refs,
        # resource refs, plan ids or provenance refs are valid BE3 evidence refs.
        # This index adds no authority and cannot widen BE3 admission because BE3
        # still validates the returned refs against the exact current request.
        current_context_refs = [str(item.ref) for item in request.context_items]
        current_evidence_refs = [
            str(item.ref)
            for item in request.context_items
            if item.kind in {
                "FRESH_EVIDENCE",
                "WORLD_STATE",
                "RECENT_ACTION_RESULT",
                "COGNITIVE_STATE",
                "HONEYCOMB_ADVICE",
            }
            and item.freshness == "FRESH"
        ]
        current_constraint_refs = [
            str(item.ref) for item in request.context_items if item.kind == "CONSTRAINT"
        ]
        if request.constraints and "brain.constraints.current-turn" not in current_constraint_refs:
            current_constraint_refs.append("brain.constraints.current-turn")
        latest_fresh_result_ref = ""
        fresh_result_items = [
            item
            for item in request.context_items
            if item.kind in {"FRESH_EVIDENCE", "RECENT_ACTION_RESULT"}
            and item.freshness == "FRESH"
            and str(item.ref).startswith("brain.tool.result.")
        ]
        if fresh_result_items:
            latest_fresh_result_ref = max(
                fresh_result_items,
                key=lambda item: (int(item.created_at_ms), str(item.ref)),
            ).ref

        return {
            "schema": BRAIN_PROVIDER_TURN_INPUT_SCHEMA,
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "goal_ref": request.goal_ref,
            "goal_summary": request.goal_summary,
            "context_digest": request.context_digest,
            "projection_id": projection.projection_id,
            "projection_digest": projection.projection_digest,
            "created_at_ms": request.created_at_ms,
            "expires_at_ms": request.expires_at_ms,
            "constraints": list(request.constraints),
            "context": context,
            "admission_surface": {
                "schema": "brain_provider_current_admission_surface_v0_1",
                "context_refs": current_context_refs,
                "fresh_evidence_refs": current_evidence_refs,
                "constraint_refs": current_constraint_refs,
                "latest_tool_result_ref": str(latest_fresh_result_ref or ""),
                "evidence_refs_are_top_level_context_refs_only": True,
                "nested_payload_ids_are_not_evidence_refs": True,
                "provider_may_not_widen_this_index": True,
            },
            "sensory_attachment_digest": request.sensory_attachment_digest,
            "sensory_attachment_budget": request.sensory_attachment_budget.to_dict(),
            "sensory_attachments": [item.provider_dict() for item in sensory_materializations],
            "sensory_attachment_count": len(sensory_materializations),
            "raw_media_embedded_in_context": False,
            "filesystem_path_exposed": False,
            "authority": BrainAuthorityFence().to_dict(),
            "output_contract": {
                "schema": BRAIN_PROVIDER_CANDIDATE_SCHEMA,
                "intent_schema": BRAIN_INTENT_CANDIDATE_SCHEMA,
                "intent_kind_allowlist": sorted(BRAIN_INTENT_KINDS),
                # RTU1R provider-neutral semantic port.  Provider adapters may
                # internally encode different wire protocols, but REQUEST_REASONING
                # must normalize to one opaque product-issued capability_handle plus
                # typed arguments.  Koyori-private identity and grounding remain
                # host-owned even though historical BE0 internal fields still exist
                # for backward-compatible internal tests/other intent kinds.
                "request_reasoning_identity_surface": "capability_handle_plus_typed_arguments",
                "request_reasoning_provider_supplies_internal_identity": False,
                "request_reasoning_provider_supplies_grounding_provenance": False,
                "request_reasoning_host_owns_grounding_provenance": True,
                "request_reasoning_visible_capability_choices": visible_capability_choices,
                "request_reasoning_visible_capability_choice_count": len(visible_capability_choices),
                "request_reasoning_blocked_capability_choices": blocked_capability_choices,
                "request_reasoning_blocked_capability_choice_count": len(blocked_capability_choices),
                "request_reasoning_blocked_choices_not_selectable": True,
                "request_reasoning_fact_bound_argument_candidates_required": True,
                "request_reasoning_handle_argument_schema_pairing_required": True,
                "unadmitted_candidate_only": True,
                "chain_of_thought_not_requested": True,
            },
        }

    def _materialize_sensory_attachments(
        self,
        *,
        spec: BrainProviderSpec,
        request: BrainTurnRequest,
        now_ms: int,
        repository: BrainSensoryAttachmentRepository | None = None,
    ) -> tuple[BrainSensoryProviderMaterialization, ...]:
        manifest = build_attachment_manifest(
            request.sensory_attachments,
            budget=request.sensory_attachment_budget,
        )
        if manifest.digest != request.sensory_attachment_digest:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REQUEST_MANIFEST_DIGEST_MISMATCH")
        if not manifest.attachments:
            return ()
        if not provider_capability_supports_manifest(spec.supported_sensory_kinds, manifest):
            missing = sorted(set(manifest.required_kinds) - set(spec.supported_sensory_kinds))
            raise BrainSensoryAttachmentError(
                "EC0_PROVIDER_ATTACHMENT_CAPABILITY_MISMATCH:" + ",".join(missing)
            )
        repository = repository if repository is not None else self._sensory_attachment_repository
        if repository is None:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REPOSITORY_REQUIRED")
        return materialize_attachment_manifest(
            repository,
            manifest,
            now_ms=now_ms,
            budget=request.sensory_attachment_budget,
        )

    @staticmethod
    def _parse_worker_result(payload: Any, *, spec: BrainProviderSpec, request: BrainTurnRequest) -> dict[str, Any]:
        data = _strict_mapping(
            payload,
            allowed={"schema", "ok", "provider_id", "model_id", "request_id", "candidate", "error_code", "detail", "adapter_diagnostics"},
            required={"schema", "ok", "provider_id", "model_id", "request_id", "candidate", "error_code", "detail"},
            code="BE2_PROVIDER_WORKER_RESULT",
        )
        if data["schema"] != BRAIN_PROVIDER_WORKER_RESULT_SCHEMA:
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_RESULT_SCHEMA_INVALID")
        if str(data["provider_id"] or "") != spec.provider_id or str(data["model_id"] or "") != spec.model_id:
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_IDENTITY_MISMATCH")
        if str(data["request_id"] or "") != request.request_id:
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_REQUEST_ID_MISMATCH")
        if not isinstance(data["ok"], bool):
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_OK_INVALID")
        candidate = data["candidate"]
        if candidate is not None and not isinstance(candidate, Mapping):
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_CANDIDATE_INVALID")
        adapter_diagnostics = data.get("adapter_diagnostics", {})
        if adapter_diagnostics is None:
            adapter_diagnostics = {}
        if not isinstance(adapter_diagnostics, Mapping):
            raise BrainProviderHostError("BE2_PROVIDER_WORKER_ADAPTER_DIAGNOSTICS_INVALID")
        return {
            "ok": bool(data["ok"]),
            "candidate": deepcopy(dict(candidate)) if isinstance(candidate, Mapping) else None,
            "error_code": str(data["error_code"] or "")[:512],
            "detail": str(data["detail"] or "")[:MAX_ERROR_DETAIL_CHARS],
            "adapter_diagnostics": deepcopy(dict(adapter_diagnostics)),
        }

    def _terminate(self, active: _ActiveWorker, *, reason: str) -> None:
        with self._lock:
            if active.terminal_claimed:
                return
            active.cancel_reason = active.cancel_reason or reason
        process = active.process
        if process.poll() is not None:
            return
        try:
            process.terminate()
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
            except Exception:
                pass
            try:
                process.wait(timeout=1.0)
            except Exception:
                pass

    def _result(
        self,
        *,
        request: BrainTurnRequest,
        spec: BrainProviderSpec | None,
        provider_id: str,
        model_id: str,
        status: str,
        started: float,
        response: BrainTurnResponse | None = None,
        error_code: str = "",
        detail: str = "",
        cancel_event: threading.Event | None = None,
        worker: _ActiveWorker | None = None,
    ) -> BrainProviderInvocationResult:
        # This existing worker registry owns one terminal commit. Cancellation
        # may win throughout parsing/validation, but never rewrite a committed result.
        with self._lock:
            active = worker if worker is not None and self._active.get(request.request_id) is worker else None
            reason = active.cancel_reason if active is not None else ""
            if reason and reason != "provider_timeout":
                status, response, error_code, detail = "CANCELLED", None, "BE2_PROVIDER_CANCELLED", reason
            elif reason == "provider_timeout":
                status, response, error_code = "TIMED_OUT", None, "BE2_PROVIDER_TIMEOUT"
            elif cancel_event is not None and cancel_event.is_set():
                status, response, error_code, detail = "CANCELLED", None, "BE2_PROVIDER_CANCELLED", "session_cancelled"
            elif active is not None and time.monotonic() >= active.deadline_monotonic:
                status, response, error_code = "TIMED_OUT", None, "BE2_PROVIDER_TIMEOUT"
                detail = "Provider result reached terminal commit after its deadline."
            if active is not None:
                active.terminal_claimed = True
            if status == "COMPLETED":
                self._counters["completed"] += 1
            elif status == "CANCELLED":
                self._counters["cancelled"] += 1
            elif status == "TIMED_OUT":
                self._counters["timed_out"] += 1
        return BrainProviderInvocationResult(
            request_id=request.request_id,
            provider_id=spec.provider_id if spec is not None else str(provider_id or ""),
            model_id=spec.model_id if spec is not None else str(model_id or ""),
            status=status,
            elapsed_ms=max(0, int((time.monotonic() - started) * 1000)),
            response=response,
            error_code=str(error_code or "")[:512],
            detail=str(detail or "")[:MAX_ERROR_DETAIL_CHARS],
        )

    def invoke(
        self,
        projection: BrainContextProjection,
        request: BrainTurnRequest,
        *,
        provider_id: str,
        model_id: str,
        timeout_ms: int,
        cancel_event: threading.Event | None = None,
        cloud_consent: bool = False,
        sensory_attachment_repository: BrainSensoryAttachmentRepository | None = None,
    ) -> BrainProviderInvocationResult:
        started = time.monotonic()
        if not isinstance(projection, BrainContextProjection) or not isinstance(request, BrainTurnRequest):
            raise BrainProviderHostError("BE2_INVOCATION_INPUT_TYPE_INVALID")
        validate_projection_request_binding(projection, request)
        timeout_ms = int(timeout_ms or 0)
        if timeout_ms < 1 or timeout_ms > MAX_TIMEOUT_MS:
            raise BrainProviderHostError("BE2_PROVIDER_TIMEOUT_INVALID")
        now_ms = int(time.time() * 1000)
        if now_ms >= request.expires_at_ms:
            raise BrainProviderHostError("BE2_REQUEST_EXPIRED")
        remaining_ms = request.expires_at_ms - now_ms
        # The request TTL is the authoritative outer deadline.  A caller supplied
        # provider timeout is only an upper bound and must never require exact
        # millisecond equality with a TTL computed by another layer: doing that
        # creates a race between request creation/caller clamping and host entry.
        # Clamp here, at the owner of the provider worker lifetime, so every
        # provider/model gets the same fail-closed deadline semantics.
        effective_timeout_ms = min(timeout_ms, remaining_ms)
        if effective_timeout_ms < timeout_ms:
            with self._lock:
                self._counters["ttl_clamped"] += 1
        provider_deadline = time.monotonic() + (effective_timeout_ms / 1000.0)

        spec = self.resolve(provider_id, model_id)
        if spec is None:
            return self._result(
                request=request,
                spec=None,
                provider_id=provider_id,
                model_id=model_id,
                status="UNAVAILABLE",
                started=started,
                error_code="BE2_PROVIDER_NOT_REGISTERED",
                detail=self._registry_error or "Exact provider/model identity is not registered; fallback is forbidden.",
                cancel_event=cancel_event,
            )

        if spec.network_scope == "OFFICIAL_HTTPS" and cloud_consent is not True:
            return self._result(request=request, spec=spec, provider_id=provider_id, model_id=model_id,
                status="REJECTED", started=started, error_code="BE2_CLOUD_PROJECTION_NOT_AUTHORIZED",
                detail="Explicit authorization is required for this cloud projection.", cancel_event=cancel_event)

        try:
            sensory_materializations = self._materialize_sensory_attachments(
                spec=spec,
                request=request,
                now_ms=now_ms,
                repository=sensory_attachment_repository,
            )
        except BrainSensoryAttachmentError as exc:
            with self._lock:
                self._counters["validation_failed"] += 1
                self._last_error = str(exc)
            return self._result(
                request=request,
                spec=spec,
                provider_id=provider_id,
                model_id=model_id,
                status="REJECTED",
                started=started,
                error_code="EC0_SENSORY_ATTACHMENT_REJECTED",
                detail=str(exc),
                cancel_event=cancel_event,
            )

        provider_input = self._provider_turn_input(projection, request, sensory_materializations)
        output_contract = provider_input.get("output_contract", {})
        raw_choices = (
            output_contract.get("request_reasoning_visible_capability_choices", [])
            if isinstance(output_contract, Mapping)
            else []
        )
        raw_blocked_choices = (
            output_contract.get("request_reasoning_blocked_capability_choices", [])
            if isinstance(output_contract, Mapping)
            else []
        )
        visible_choices: list[dict[str, Any]] = []
        blocked_choices: list[dict[str, Any]] = []
        if isinstance(raw_choices, list):
            for raw in raw_choices[:64]:
                if not isinstance(raw, Mapping):
                    continue
                handle = str(raw.get("capability_handle", "") or "").strip()
                argument_schema = raw.get("argument_schema")
                if not handle or not isinstance(argument_schema, Mapping):
                    continue
                semantic_public = {
                    "purpose": str(raw.get("purpose", "") or "")[:2000],
                    "capability_family": str(raw.get("capability_family", "") or "")[:256],
                    "semantic_tags": list(raw.get("semantic_tags", []) or [])[:16] if isinstance(raw.get("semantic_tags", []), list) else [],
                    "effect_class": str(raw.get("effect_class", "") or "")[:128],
                    "availability": str(raw.get("availability", "") or "")[:128],
                    "grounding_mode": str(raw.get("grounding_mode", "") or "")[:128],
                }
                visible_choices.append({
                    "capability_handle": handle,
                    **semantic_public,
                    "capability_semantics_digest": _digest_json(semantic_public),
                    "argument_schema_digest": _digest_json(dict(argument_schema)),
                    "argument_fact_candidates": deepcopy(raw.get("argument_fact_candidates", {})) if isinstance(raw.get("argument_fact_candidates"), Mapping) else {},
                    "invocation_ready": bool(raw.get("invocation_ready", True)),
                })
        if isinstance(raw_blocked_choices, list):
            for raw in raw_blocked_choices[:64]:
                if not isinstance(raw, Mapping):
                    continue
                handle = str(raw.get("capability_handle", "") or "").strip()
                if not handle:
                    continue
                blocked_choices.append({
                    "capability_handle": handle,
                    "purpose": str(raw.get("purpose", "") or "")[:2000],
                    "capability_family": str(raw.get("capability_family", "") or "")[:256],
                    "semantic_tags": list(raw.get("semantic_tags", []) or [])[:16] if isinstance(raw.get("semantic_tags", []), list) else [],
                    "missing_prerequisites": deepcopy(raw.get("missing_prerequisites", [])) if isinstance(raw.get("missing_prerequisites"), list) else [],
                    "argument_fact_candidates": deepcopy(raw.get("argument_fact_candidates", {})) if isinstance(raw.get("argument_fact_candidates"), Mapping) else {},
                    "invocation_ready": False,
                })
        context_fact_trace: list[dict[str, Any]] = []
        for raw in list(provider_input.get("context", []) or [])[:64]:
            if not isinstance(raw, Mapping):
                continue
            payload = raw.get("payload")
            payload_map = dict(payload) if isinstance(payload, Mapping) else {}
            output_schema = str(payload_map.get("output_schema", "") or "")
            catalog_match_handles: list[str] = []
            catalog_match_pairs: list[dict[str, str]] = []
            catalog_query = ""
            catalog_match_count: int | None = None
            session_fact_trace: list[dict[str, Any]] = []
            if (
                str(raw.get("source_schema", "") or "") == "resident_brain_session_fact_shelf_v0_1"
                or str(payload_map.get("schema", "") or "") == "resident_brain_session_fact_shelf_v0_1"
            ):
                raw_facts = payload_map.get("facts", [])
                if isinstance(raw_facts, list):
                    for fact in raw_facts[:64]:
                        if not isinstance(fact, Mapping):
                            continue
                        value = fact.get("value")
                        session_fact_trace.append({
                            "fact_kind": str(fact.get("fact_kind", "") or "")[:128],
                            "subject_ref": str(fact.get("subject_ref", "") or "")[:512],
                            "bundle_id": str(fact.get("bundle_id", "") or "")[:256],
                            "validity": str(fact.get("validity", "") or "")[:64],
                            "value": deepcopy(dict(value)) if isinstance(value, Mapping) else {},
                        })
            if output_schema in {
                "resident_body_capability_catalog_search_result_v0_1",
                "resident_body_capability_catalog_expand_result_v0_1",
            }:
                output = payload_map.get("output", {})
                if isinstance(output, Mapping):
                    if output_schema == "resident_body_capability_catalog_search_result_v0_1":
                        catalog_query = str(output.get("query", "") or "")[:512]
                        raw_match_count = output.get("match_count")
                        if isinstance(raw_match_count, int) and not isinstance(raw_match_count, bool):
                            catalog_match_count = max(0, min(int(raw_match_count), 64))
                    matches = output.get("matches", [])
                else:
                    matches = []
                if isinstance(matches, list):
                    for match in matches[:64]:
                        if not isinstance(match, Mapping):
                            continue
                        handle = str(match.get("capability_handle", "") or "").strip()
                        if handle:
                            catalog_match_handles.append(handle)
                            argument_schema = match.get("argument_schema")
                            catalog_match_pairs.append({
                                "capability_handle": handle,
                                "argument_schema_digest": (
                                    _digest_json(dict(argument_schema)) if isinstance(argument_schema, Mapping) else ""
                                ),
                            })
            context_fact_trace.append({
                "kind": str(raw.get("kind", "") or "")[:128],
                "ref": str(raw.get("ref", "") or "")[:512],
                "source_schema": str(raw.get("source_schema", "") or "")[:256],
                "freshness": str(raw.get("freshness", "") or "")[:64],
                "content_hash": str(raw.get("content_hash", "") or "")[:128],
                "payload_digest": _digest_json(payload_map) if isinstance(payload, Mapping) else _digest_json(payload),
                "public_result_status": str(payload_map.get("status", "") or "")[:128],
                "public_result_ok": payload_map.get("ok") if isinstance(payload_map.get("ok"), bool) else None,
                "public_result_reason": str(payload_map.get("reason", "") or "")[:512],
                "public_result_capability_handle": str(payload_map.get("capability_handle", "") or "")[:512],
                "prerequisite_feedback": deepcopy(payload_map.get("prerequisite_feedback", {})) if isinstance(payload_map.get("prerequisite_feedback"), Mapping) else {},
                "output_schema": output_schema[:256],
                "catalog_query": catalog_query,
                "catalog_match_count": catalog_match_count,
                "catalog_match_handles": catalog_match_handles,
                "catalog_match_pairs": catalog_match_pairs,
                "session_fact_trace": session_fact_trace,
            })

        visibility_entry = {
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "context_digest": request.context_digest,
            "goal_summary_digest": _digest_json(str(provider_input.get("goal_summary", "") or "")),
            "constraints_digest": _digest_json(list(provider_input.get("constraints", []) or [])),
            "context_fact_trace": context_fact_trace,
            "context_fact_trace_digest": _digest_json(context_fact_trace),
            "visible_choice_count": len(visible_choices),
            "visible_choices": visible_choices,
            "visible_choice_set_digest": _digest_json(visible_choices),
            "blocked_choice_count": len(blocked_choices),
            "blocked_choices": blocked_choices,
            "blocked_choice_set_digest": _digest_json(blocked_choices),
            "adapter_candidate_schema_digest": "",
            "adapter_visible_choice_set_digest": "",
            "adapter_visible_choices": [],
            "provider_disposition": "",
            "provider_intent_kind": "",
            "provider_selected_capability_handle": "",
            "provider_argument_digest": "",
            "provider_catalog_search_query": "",
            "provider_catalog_search_limit": None,
        }
        with self._lock:
            self._visibility_trace.append(visibility_entry)
            if len(self._visibility_trace) > self._visibility_trace_limit:
                del self._visibility_trace[: len(self._visibility_trace) - self._visibility_trace_limit]
        envelope = {
            "schema": BRAIN_PROVIDER_WORKER_REQUEST_SCHEMA,
            "provider_id": spec.provider_id,
            "model_id": spec.model_id,
            "network_scope": spec.network_scope,
            "settings": deepcopy(dict(spec.settings)),
            "provider_capabilities": {
                "supported_sensory_kinds": list(spec.supported_sensory_kinds),
                "capability_match_enforced": True,
                "hidden_fallback": False,
            },
            "turn": provider_input,
            "authority": {
                "provider_is_reasoning_resource_only": True,
                "direct_execution": False,
                "runtime_plan": False,
                "runner": False,
                "input": False,
                "memory_write": False,
                "scene_truth_write": False,
                "cognitive_state_write": False,
                "capability_admission": False,
                "trust": False,
                "lan_public_network": False,
            },
        }
        stdin_bytes = _canonical_json(envelope).encode("utf-8")
        if len(stdin_bytes) > spec.max_input_bytes:
            return self._result(
                request=request,
                spec=spec,
                provider_id=provider_id,
                model_id=model_id,
                status="REJECTED",
                started=started,
                error_code="BE2_PROVIDER_INPUT_TOO_LARGE",
                detail="Bounded provider turn input exceeds this provider adapter input budget.",
                cancel_event=cancel_event,
            )

        from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
        try:
            require_device_health_admission(workload="brain_invoke", health_service=self._device_health_service)
        except DeviceHealthAdmissionError as exc:
            return self._result(request=request, spec=spec, provider_id=provider_id, model_id=model_id,
                status="REJECTED", started=started, error_code=exc.code, detail=str(exc), cancel_event=cancel_event)
        if time.monotonic() >= provider_deadline or int(time.time() * 1000) >= request.expires_at_ms:
            return self._result(request=request, spec=spec, provider_id=provider_id, model_id=model_id,
                status="REJECTED", started=started, error_code="BE2_REQUEST_EXPIRED", detail="Request expired before worker issue.", cancel_event=cancel_event)

        if cancel_event is not None and cancel_event.is_set():
            return self._result(
                request=request, spec=spec, provider_id=provider_id, model_id=model_id,
                status="CANCELLED", started=started, error_code="BE2_PROVIDER_CANCELLED",
                detail="Session cancelled before worker issue.", cancel_event=cancel_event,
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
            with self._lock:
                self._counters["worker_failed"] += 1
                self._last_error = f"{type(exc).__name__}: {exc}"
            return self._result(
                request=request,
                spec=spec,
                provider_id=provider_id,
                model_id=model_id,
                status="UNAVAILABLE",
                started=started,
                error_code="BE2_PROVIDER_WORKER_START_FAILED",
                detail=self._last_error,
                cancel_event=cancel_event,
            )

        active = _ActiveWorker(
            request_id=request.request_id,
            session_id=request.session_id,
            process=process,
            spec=spec,
            containment=containment,
            deadline_monotonic=provider_deadline,
        )
        with self._lock:
            if request.request_id in self._active:
                containment.close()
                self._terminate(active, reason="duplicate_request_id")
                raise BrainProviderHostError("BE2_REQUEST_ALREADY_ACTIVE")
            self._active[request.request_id] = active
            self._counters["started"] += 1

        stdout = b""
        stderr = b""
        try:
            try:
                remaining_provider_seconds = provider_deadline - time.monotonic()
                if remaining_provider_seconds <= 0:
                    raise subprocess.TimeoutExpired(process.args, 0.0)
                first_communication = True
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        self._terminate(active, reason="session_cancelled")
                    remaining_provider_seconds = provider_deadline - time.monotonic()
                    if remaining_provider_seconds <= 0:
                        raise subprocess.TimeoutExpired(process.args, 0.0)
                    try:
                        stdout, stderr = process.communicate(
                            input=stdin_bytes if first_communication else None,
                            timeout=min(0.05, max(0.001, remaining_provider_seconds)),
                        )
                        break
                    except subprocess.TimeoutExpired:
                        first_communication = False
                        if time.monotonic() >= provider_deadline:
                            raise
            except subprocess.TimeoutExpired:
                self._terminate(active, reason="provider_timeout")
                try:
                    stdout, stderr = process.communicate(timeout=1.0)
                except Exception:
                    stdout, stderr = b"", b""
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="TIMED_OUT",
                    started=started,
                    error_code="BE2_PROVIDER_TIMEOUT",
                    detail="Provider turn exceeded its host-owned timeout and was terminated.",
                    cancel_event=cancel_event, worker=active,
                )

            if active.cancel_reason:
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="CANCELLED",
                    started=started,
                    error_code="BE2_PROVIDER_CANCELLED",
                    detail=active.cancel_reason,
                    cancel_event=cancel_event, worker=active,
                )

            if process.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace")[-MAX_ERROR_DETAIL_CHARS:]
                with self._lock:
                    self._counters["worker_failed"] += 1
                    self._last_error = detail or f"worker exit {process.returncode}"
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="UNAVAILABLE",
                    started=started,
                    error_code="BE2_PROVIDER_WORKER_EXIT",
                    detail=self._last_error,
                    cancel_event=cancel_event, worker=active,
                )

            if len(stdout) > spec.max_output_bytes:
                with self._lock:
                    self._counters["protocol_failed"] += 1
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="PROTOCOL_ERROR",
                    started=started,
                    error_code="BE2_PROVIDER_OUTPUT_TOO_LARGE",
                    detail="Provider output exceeded the trusted adapter budget.",
                    cancel_event=cancel_event, worker=active,
                )

            try:
                raw = json.loads(stdout.decode("utf-8"))
                parsed = self._parse_worker_result(raw, spec=spec, request=request)
            except Exception as exc:
                with self._lock:
                    self._counters["protocol_failed"] += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="PROTOCOL_ERROR",
                    started=started,
                    error_code="BE2_PROVIDER_PROTOCOL_INVALID",
                    detail=self._last_error,
                    cancel_event=cancel_event, worker=active,
                )

            adapter_diag = parsed.get("adapter_diagnostics", {})
            if isinstance(adapter_diag, Mapping):
                with self._lock:
                    for item in reversed(self._visibility_trace):
                        if item.get("request_id") == request.request_id:
                            item["adapter_candidate_schema_digest"] = str(adapter_diag.get("candidate_schema_digest", "") or "")[:128]
                            item["adapter_visible_choice_set_digest"] = str(adapter_diag.get("visible_choice_set_digest", "") or "")[:128]
                            raw_adapter_choices = adapter_diag.get("visible_choices", [])
                            item["adapter_visible_choices"] = deepcopy(raw_adapter_choices[:64]) if isinstance(raw_adapter_choices, list) else []
                            break
            if not parsed["ok"]:
                detail = str(parsed["detail"] or parsed["error_code"] or "BE2_PROVIDER_UNAVAILABLE")[:MAX_ERROR_DETAIL_CHARS]
                with self._lock:
                    self._counters["worker_failed"] += 1
                    self._last_error = detail
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="UNAVAILABLE",
                    started=started,
                    error_code=parsed["error_code"] or "BE2_PROVIDER_UNAVAILABLE",
                    detail=detail,
                    cancel_event=cancel_event, worker=active,
                )
            if parsed["candidate"] is None:
                with self._lock:
                    self._counters["protocol_failed"] += 1
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="PROTOCOL_ERROR",
                    started=started,
                    error_code="BE2_PROVIDER_CANDIDATE_MISSING",
                    detail="Successful provider result must contain one BE0 provider candidate.",
                    cancel_event=cancel_event, worker=active,
                )

            try:
                response = validate_brain_provider_candidate(
                    request,
                    parsed["candidate"],
                    provider_id=spec.provider_id,
                    model_id=spec.model_id,
                    received_at_ms=int(time.time() * 1000),
                )
            except Exception as exc:
                with self._lock:
                    self._counters["validation_failed"] += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                return self._result(
                    request=request,
                    spec=spec,
                    provider_id=provider_id,
                    model_id=model_id,
                    status="REJECTED",
                    started=started,
                    error_code="BE2_PROVIDER_CANDIDATE_REJECTED",
                    detail=self._last_error,
                    cancel_event=cancel_event, worker=active,
                )
            with self._lock:
                for item in reversed(self._visibility_trace):
                    if item.get("request_id") == request.request_id:
                        item["provider_disposition"] = str(response.disposition or "")
                        item["provider_intent_kind"] = str(response.intent.intent_kind if response.intent is not None else "")
                        selected_handle = str(response.intent.capability_handle if response.intent is not None else "")
                        item["provider_selected_capability_handle"] = selected_handle
                        selected_arguments = dict(response.intent.arguments) if response.intent is not None else {}
                        item["provider_argument_digest"] = _digest_json(selected_arguments) if response.intent is not None else ""
                        selected_choice = next(
                            (choice for choice in visible_choices if str(choice.get("capability_handle", "") or "") == selected_handle),
                            None,
                        )
                        if isinstance(selected_choice, Mapping):
                            tags = {str(tag or "").strip().lower() for tag in list(selected_choice.get("semantic_tags", []) or [])}
                            if {"catalog", "capability", "search"}.issubset(tags):
                                raw_query = selected_arguments.get("query")
                                if isinstance(raw_query, str):
                                    item["provider_catalog_search_query"] = raw_query[:512]
                                raw_limit = selected_arguments.get("limit")
                                if isinstance(raw_limit, int) and not isinstance(raw_limit, bool):
                                    item["provider_catalog_search_limit"] = max(1, min(int(raw_limit), 64))
                        break
            return self._result(
                request=request,
                spec=spec,
                provider_id=provider_id,
                model_id=model_id,
                status="COMPLETED",
                started=started,
                response=response,
                detail=str(parsed.get("detail") or "")[:MAX_ERROR_DETAIL_CHARS],
                cancel_event=cancel_event, worker=active,
            )
        finally:
            if active.containment is not None:
                active.containment.close()
            with self._lock:
                self._active.pop(request.request_id, None)

    def cancel_request(self, request_id: str, *, reason: str = "local_cancel") -> bool:
        request_id = str(request_id or "").strip()
        if not request_id:
            return False
        with self._lock:
            active = self._active.get(request_id)
            if active is None or active.terminal_claimed or active.cancel_reason:
                return False
            active.cancel_reason = str(reason or "local_cancel")
        self._terminate(active, reason=reason)
        # Accepted signal only; invoke owns terminal commit and worker cleanup.
        return True

    def cancel_session(self, session_id: str, *, reason: str = "session_terminal_cleanup") -> int:
        session_id = str(session_id or "").strip()
        with self._lock:
            active = [item for item in self._active.values() if item.session_id == session_id]
        return sum(self.cancel_request(item.request_id, reason=reason) for item in active)

    def active_worker_count(self, *, session_id: str = "") -> int:
        with self._lock:
            if not session_id:
                return len(self._active)
            return sum(1 for item in self._active.values() if item.session_id == session_id)

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": "brain_provider_host_diagnostics_v0_1",
                "contract": BRAIN_PROVIDER_HOST_CONTRACT,
                "registered_provider_count": len(self._specs),
                "registered_identities": [
                    {
                        "provider_id": provider_id,
                        "model_id": model_id,
                        "network_scope": spec.network_scope,
                        "supported_sensory_kinds": list(spec.supported_sensory_kinds),
                    }
                    for (provider_id, model_id), spec in sorted(self._specs.items())
                ],
                "registry_blocked": self._registry_blocked,
                "registry_error": self._registry_error,
                "active_worker_count": len(self._active),
                "started_count": self._counters["started"],
                "completed_count": self._counters["completed"],
                "timeout_count": self._counters["timed_out"],
                "cancelled_count": self._counters["cancelled"],
                "worker_failure_count": self._counters["worker_failed"],
                "protocol_failure_count": self._counters["protocol_failed"],
                "validation_failure_count": self._counters["validation_failed"],
                "request_ttl_clamp_count": self._counters["ttl_clamped"],
                "last_error": self._last_error,
                "capability_visibility_trace": deepcopy(self._visibility_trace),
                "capability_visibility_trace_count": len(self._visibility_trace),
                "capability_visibility_trace_bounded": True,
                "capability_visibility_trace_chain_of_thought": False,
                "one_process_per_turn": True,
                "exact_identity_only": True,
                "automatic_fallback": False,
                "sensory_attachment_contract_present": True,
                "sensory_attachment_repository_bound": self._sensory_attachment_repository is not None,
                "provider_sensory_capability_match_required": True,
                "provider_filesystem_path_exposed": False,
                "raw_media_in_be1_context": False,
                "provider_owned_scheduler": False,
                "chain_of_thought_persisted": False,
                "runtime_plan_created": False,
                "runner_dispatched": False,
                "input_authority": False,
                "memory_write_authority": False,
                "scene_truth_authority": False,
                "cognitive_state_write_authority": False,
                "capability_admission_authority": False,
                "trust_authority": False,
                "lan_public_network_authority": False,
            }


def brain_provider_host_authority_facts() -> dict[str, Any]:
    return {
        "schema": "brain_provider_host_authority_facts_v0_1",
        "contract": BRAIN_PROVIDER_HOST_CONTRACT,
        "provider_invocation_present": True,
        "replaceable_provider_adapter_present": True,
        "exact_registry_identity_required": True,
        "automatic_provider_fallback_present": False,
        "sensory_attachment_contract_present": True,
        "provider_sensory_capability_match_required": True,
        "provider_filesystem_path_exposed": False,
        "raw_media_in_be1_context": False,
        "context_projection_owned_by_be1": True,
        "long_horizon_scheduler_present": False,
        "runtime_plan_creation_present": False,
        "runner_dispatch_present": False,
        "input_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "cognitive_state_write_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "lan_public_network_authority": False,
    }


__all__ = [
    "BRAIN_PROVIDER_HOST_CONTRACT",
    "BRAIN_PROVIDER_REGISTRY_SCHEMA",
    "BRAIN_PROVIDER_WORKER_REQUEST_SCHEMA",
    "BRAIN_PROVIDER_TURN_INPUT_SCHEMA",
    "BRAIN_PROVIDER_WORKER_RESULT_SCHEMA",
    "BRAIN_PROVIDER_INVOCATION_RESULT_SCHEMA",
    "BrainProviderHostError",
    "BrainProviderSpec",
    "BrainProviderRegistry",
    "BrainProviderInvocationResult",
    "BrainProviderHost",
    "brain_provider_host_authority_facts",
]
