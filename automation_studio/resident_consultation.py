from __future__ import annotations

"""Bounded vision consultation provider boundary for the Koyori Resident.

R5B turns the R5A consultation envelope + ephemeral visual artifact into a
model answer, but deliberately does *not* turn a model into an execution
surface. Providers run in isolated child processes selected by an exact,
host-owned registry. Model output is advisory text only: no Runner,
RuntimePlan, input, shell, Blueprint mutation, or hidden request queue.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Callable, Iterable, Mapping, Sequence

from automation_studio.process_containment import ProcessContainmentLease, attach_process_to_parent_lifetime

RESIDENT_CONSULTATION_PROVIDER_REGISTRY_SCHEMA = "resident_consultation_provider_registry_v0_1"
RESIDENT_CONSULTATION_WORKER_REQUEST_SCHEMA = "resident_consultation_provider_worker_request_v0_1"
RESIDENT_CONSULTATION_RESULT_SCHEMA = "resident_consultation_provider_result_v0_1"
RESIDENT_CONSULTATION_SERVICE_SCHEMA = "resident_consultation_service_v0_1"
RESIDENT_CONSULTATION_CONTRACT = (
    "fresh_resident_context_plus_grounded_multiscale_visual_evidence_to_exact_registry_bounded_"
    "subprocess_vision_consultation_observed_vs_inferred_advisory_only_no_tools_no_execution_no_"
    "runner_no_runtimeplan_no_input_no_shell_no_blueprint_mutation_no_hidden_queue_v0_2"
)
RESIDENT_CONSULTATION_PROVIDER_REGISTRY_ENV = "AUTOMATION_STUDIO_RESIDENT_CONSULTATION_PROVIDER_REGISTRY"
DEFAULT_CONSULTATION_REGISTRY_RELATIVE = Path("config") / "resident_consultation_provider_registry.json"
DEFAULT_CONSULTATION_TIMEOUT_MS = 90_000
MAX_CONSULTATION_TIMEOUT_MS = 120_000
MAX_USER_TEXT = 8_000
MAX_HISTORY_TURNS = 12
MAX_HISTORY_TEXT = 4_000
MAX_PROVIDER_CONTEXT_BYTES = 196_608
MAX_PROVIDER_OUTPUT_BYTES = 1_048_576

CONSULTATION_OK = "CONSULTATION_OK"
CONSULTATION_BUSY = "CONSULTATION_BUSY"
CONSULTATION_PROVIDER_UNAVAILABLE = "CONSULTATION_PROVIDER_UNAVAILABLE"
CONSULTATION_PROVIDER_TIMEOUT = "CONSULTATION_PROVIDER_TIMEOUT"
CONSULTATION_PROVIDER_FAILED = "CONSULTATION_PROVIDER_FAILED"
CONSULTATION_PROVIDER_CANCELLED = "CONSULTATION_PROVIDER_CANCELLED"
CONSULTATION_CONTEXT_FAILED = "CONSULTATION_CONTEXT_FAILED"
CONSULTATION_VISUAL_ARTIFACT_INVALID = "CONSULTATION_VISUAL_ARTIFACT_INVALID"
CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED = "CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED"

NowMs = Callable[[], int]


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _strict_mapping(value: Any, *, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return dict(value)


def _bounded_text(value: Any, limit: int) -> str:
    return str(value or "")[: max(0, int(limit))]


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sanitize_history(value: Any) -> list[dict[str, str]]:
    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise ValueError("conversation_history must be an array")
    if len(value) > MAX_HISTORY_TURNS:
        value = value[-MAX_HISTORY_TURNS:]
    result: list[dict[str, str]] = []
    for item in value:
        data = _strict_mapping(item, name="conversation_history item")
        extra = set(data) - {"role", "content"}
        if extra:
            raise ValueError(f"conversation_history unexpected fields: {sorted(extra)}")
        role = str(data.get("role", "") or "").strip().lower()
        if role not in {"user", "assistant"}:
            raise ValueError("conversation_history role must be user or assistant")
        content = _bounded_text(data.get("content"), MAX_HISTORY_TEXT).strip()
        if not content:
            continue
        result.append({"role": role, "content": content})
    return result


def consultation_visual_context_required(user_text: Any) -> bool:
    """Conservatively decide whether the *current* user turn needs screen pixels.

    Generic conversation stays text-only so a resident vision model cannot let a
    permanently attached screenshot hijack greetings or unrelated questions.
    Explicit screen/UI/image wording opts the turn into fresh visual evidence.
    """
    text = str(user_text or "").strip().casefold()
    if not text:
        return False
    phrases = (
        # Chinese
        "屏幕", "桌面", "窗口", "图标", "按钮", "界面", "截图", "图片", "画面",
        "弹窗", "菜单", "光标", "鼠标", "报错", "错误提示", "看得到", "能看到",
        "看见", "看看", "看一下屏幕", "看看屏幕", "这里显示", "屏幕上", "桌面上",
        # Japanese
        "画面", "デスクトップ", "ウィンドウ", "アイコン", "ボタン", "スクショ",
        "画像", "エラー", "ダイアログ", "見える", "見えて", "表示されて",
        # English
        "screen", "desktop", "window", "icon", "button", "screenshot", "image",
        "dialog", "popup", "cursor", "mouse", "error message", "can you see",
        "what do you see", "look at the screen", "visible on",
    )
    return any(phrase in text for phrase in phrases)


def _provider_context_projection(context: Mapping[str, Any]) -> dict[str, Any]:
    data = _mapping(context)
    visual = _mapping(data.get("visual"))
    artifact = _mapping(visual.get("artifact"))
    artifacts = visual.get("artifacts", [])
    if not isinstance(artifacts, list) or not artifacts:
        artifacts = [artifact] if artifact else []
    current = _mapping(data.get("current"))
    recent = data.get("recent", [])
    if not isinstance(recent, list):
        recent = []
    foreground = _mapping(data.get("foreground") or visual.get("foreground"))
    target = _mapping(foreground.get("target"))
    evidence = []
    for item in artifacts[:3]:
        if not isinstance(item, Mapping):
            continue
        evidence.append({
            "artifact_id": str(item.get("artifact_id", "") or ""),
            "role": str(item.get("role", "") or "")[:128],
            "width": int(item.get("width", 0) or 0),
            "height": int(item.get("height", 0) or 0),
            "created_at_ms": int(item.get("created_at_ms", 0) or 0),
            "source_region_screen": deepcopy(_mapping(item.get("source_region_screen"))),
            "source_frame_manifest": deepcopy(_mapping(item.get("source_frame_manifest"))),
        })
    return {
        "schema": "resident_consultation_provider_context_v0_2",
        "current": deepcopy(current),
        "recent": deepcopy(recent[-6:]),
        "foreground_target": {
            "title": str(target.get("title", "") or "")[:512],
            "class_name": str(target.get("class_name", "") or "")[:256],
            "process_id": int(target.get("process_id", 0) or 0),
            "process_executable": str(target.get("process_executable", "") or "")[:1024],
            "dpi": int(target.get("dpi", 0) or 0),
            "target_region_screen": deepcopy(_mapping(target.get("target_region_screen"))),
            "age_ms": int(target.get("age_ms", 0) or 0),
            "fresh": bool(target.get("fresh", False)),
            "selection_reason": str(foreground.get("target_reason", "") or "")[:128],
        },
        "visual": {
            "primary_artifact_id": str(artifact.get("artifact_id", "") or ""),
            "evidence": evidence,
            "single_detached_source_frame": bool(visual.get("single_detached_source_frame", False)),
        },
        "execution_authority": False,
        "raw_pixel_payload_in_prompt": False,
    }


@dataclass(frozen=True)
class ResidentConsultationProviderSpec:
    provider_id: str
    model_id: str
    worker_argv: tuple[str, ...]
    settings: Mapping[str, Any] = field(default_factory=dict)
    env_allowlist: tuple[str, ...] = ()
    working_directory: str = ""
    termination_grace_ms: int = 250
    max_output_bytes: int = MAX_PROVIDER_OUTPUT_BYTES

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ResidentConsultationProviderSpec":
        data = dict(payload)
        allowed = {
            "provider_id", "model_id", "worker_argv", "settings", "env_allowlist",
            "working_directory", "termination_grace_ms", "max_output_bytes",
        }
        extra = set(data) - allowed
        if extra:
            raise ValueError(f"CONSULTATION_PROVIDER_SPEC_ADDITIONAL_FIELDS:{sorted(extra)}")
        provider_id = str(data.get("provider_id", "") or "").strip()
        model_id = str(data.get("model_id", "") or "").strip()
        argv = data.get("worker_argv")
        if not provider_id or not model_id:
            raise ValueError("CONSULTATION_PROVIDER_IDENTITY_REQUIRED")
        if not isinstance(argv, list) or not argv or any(not str(item or "").strip() for item in argv):
            raise ValueError("CONSULTATION_PROVIDER_WORKER_ARGV_INVALID")
        settings = data.get("settings", {})
        env_allowlist = data.get("env_allowlist", [])
        if not isinstance(settings, Mapping) or not isinstance(env_allowlist, list):
            raise ValueError("CONSULTATION_PROVIDER_SETTINGS_INVALID")
        grace = int(data.get("termination_grace_ms", 250) or 250)
        max_output = int(data.get("max_output_bytes", MAX_PROVIDER_OUTPUT_BYTES) or MAX_PROVIDER_OUTPUT_BYTES)
        if grace < 25 or grace > 5000 or max_output < 4096 or max_output > 16 * 1024 * 1024:
            raise ValueError("CONSULTATION_PROVIDER_BOUNDS_INVALID")
        return cls(
            provider_id=provider_id,
            model_id=model_id,
            worker_argv=tuple(str(item) for item in argv),
            settings=deepcopy(dict(settings)),
            env_allowlist=tuple(str(item) for item in env_allowlist if str(item or "").strip()),
            working_directory=str(data.get("working_directory", "") or ""),
            termination_grace_ms=grace,
            max_output_bytes=max_output,
        )

    def argv(self, project_root: Path) -> tuple[str, ...]:
        replacements = {"{python}": sys.executable, "{project_root}": str(project_root)}
        values: list[str] = []
        for raw in self.worker_argv:
            value = str(raw)
            for token, replacement in replacements.items():
                value = value.replace(token, replacement)
            values.append(value)
        return tuple(values)

    def cwd(self, project_root: Path) -> str:
        raw = str(self.working_directory or "").strip()
        if not raw:
            return str(project_root)
        return str(Path(raw.replace("{project_root}", str(project_root))).expanduser())


@dataclass(frozen=True)
class ResidentConsultationProviderRegistry:
    specs: tuple[ResidentConsultationProviderSpec, ...]
    default_provider_id: str
    default_model_id: str

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ResidentConsultationProviderRegistry":
        data = dict(payload)
        if set(data) - {"schema", "default", "providers"}:
            raise ValueError("CONSULTATION_PROVIDER_REGISTRY_ADDITIONAL_FIELDS")
        if data.get("schema") != RESIDENT_CONSULTATION_PROVIDER_REGISTRY_SCHEMA:
            raise ValueError("CONSULTATION_PROVIDER_REGISTRY_SCHEMA_INVALID")
        default = _strict_mapping(data.get("default"), name="default")
        providers = data.get("providers")
        if not isinstance(providers, list):
            raise ValueError("CONSULTATION_PROVIDER_REGISTRY_PROVIDERS_INVALID")
        specs = tuple(ResidentConsultationProviderSpec.from_dict(item) for item in providers)
        identities = {(item.provider_id, item.model_id) for item in specs}
        if len(identities) != len(specs):
            raise ValueError("CONSULTATION_PROVIDER_REGISTRY_DUPLICATE")
        provider_id = str(default.get("provider_id", "") or "").strip()
        model_id = str(default.get("model_id", "") or "").strip()
        if (provider_id, model_id) not in identities:
            raise ValueError("CONSULTATION_PROVIDER_DEFAULT_NOT_REGISTERED")
        return cls(specs=specs, default_provider_id=provider_id, default_model_id=model_id)

    @classmethod
    def from_file(cls, path: str | Path) -> "ResidentConsultationProviderRegistry":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, Mapping):
            raise ValueError("CONSULTATION_PROVIDER_REGISTRY_NOT_OBJECT")
        return cls.from_dict(data)


@dataclass
class _ActiveWorker:
    request_id: str
    process: subprocess.Popen[bytes]
    spec: ResidentConsultationProviderSpec
    containment: ProcessContainmentLease | None = None
    cancel_reason: str = ""


class ResidentConsultationProviderHost:
    def __init__(
        self,
        registry: ResidentConsultationProviderRegistry | None,
        *,
        project_root: str | Path,
        state_dir: str | Path,
        registry_path: str = "",
        registry_error: str = "",
        now_ms: NowMs | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.state_dir = Path(state_dir).resolve(strict=False)
        self.visual_root = (self.state_dir / "visual_context").resolve(strict=False)
        self.registry = registry
        self.registry_path = str(registry_path or "")
        self.registry_error = str(registry_error or "")
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._specs = {(item.provider_id, item.model_id): item for item in (registry.specs if registry else ())}
        self._lock = threading.RLock()
        self._active: dict[str, _ActiveWorker] = {}
        self._counters = {"started": 0, "completed": 0, "timed_out": 0, "cancelled": 0, "failed": 0, "protocol_failed": 0}
        self._last_error = self.registry_error
        self._model_catalog_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @classmethod
    def create_default(cls, *, project_root: str | Path, state_dir: str | Path, now_ms: NowMs | None = None) -> "ResidentConsultationProviderHost":
        root = Path(project_root).resolve()
        configured = str(os.environ.get(RESIDENT_CONSULTATION_PROVIDER_REGISTRY_ENV, "") or "").strip()
        path = Path(configured).expanduser().resolve() if configured else (root / DEFAULT_CONSULTATION_REGISTRY_RELATIVE).resolve()
        try:
            registry = ResidentConsultationProviderRegistry.from_file(path)
            return cls(registry, project_root=root, state_dir=state_dir, registry_path=str(path), now_ms=now_ms)
        except Exception as exc:
            return cls(None, project_root=root, state_dir=state_dir, registry_path=str(path), registry_error=f"{type(exc).__name__}: {exc}", now_ms=now_ms)

    def default_identity(self) -> tuple[str, str]:
        if self.registry is None:
            return "", ""
        return self.registry.default_provider_id, self.registry.default_model_id

    def local_provider_for_resource(self, endpoint: str, model_id: str) -> str:
        """Adapt registry namespaces by exact trusted endpoint/model, without model fallback."""
        from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
        base = normalize_local_ollama_base_url(endpoint)
        expected = (self.project_root / "provider_workers/ollama_resident_consultation_worker.py").resolve()
        candidates = set()
        for provider in {p for p,_ in self._specs}:
            spec = self._resolve_spec(provider,model_id)
            if spec is None:
                continue
            argv = spec.argv(self.project_root)
            if (len(argv)==2 and Path(argv[0]).resolve()==Path(sys.executable).resolve()
                    and Path(argv[1]).resolve()==expected
                    and normalize_local_ollama_base_url(spec.settings.get("api_base_url"))==base):
                candidates.add(provider)
        if len(candidates)!=1:
            raise ValueError("CONVERSATION_LOCAL_RESOURCE_NOT_UNIQUE_OR_UNAVAILABLE")
        return candidates.pop()

    @staticmethod
    def _valid_model_id(model_id: str) -> bool:
        value = str(model_id or "").strip()
        if not value or len(value) > 256:
            return False
        return all(ord(ch) >= 32 and ch not in {"\r", "\n", "\x00"} for ch in value)

    def _provider_specs(self, provider_id: str) -> list[ResidentConsultationProviderSpec]:
        provider = str(provider_id or "").strip()
        return [spec for (registered_provider, _model), spec in self._specs.items() if registered_provider == provider]

    @staticmethod
    def _unknown_model_entry(model_id: str, *, source: str = "registry") -> dict[str, Any]:
        return {
            "model_id": str(model_id or "").strip(),
            "capabilities": [],
            "capabilities_known": False,
            "supports_text": False,
            "supports_vision": False,
            "supports_tools": False,
            "supports_thinking": False,
            "capability_source": source,
            "capability_error": "",
            "metadata_only": True,
            "model_invocation_performed": False,
        }

    def model_catalog(self, provider_id: str = "", *, force_refresh: bool = False) -> dict[str, Any]:
        default_provider, default_model = self.default_identity()
        provider = str(provider_id or default_provider).strip()
        specs = self._provider_specs(provider)
        if not provider or not specs:
            raise RuntimeError(f"{CONSULTATION_PROVIDER_UNAVAILABLE}:{provider}")
        registered = sorted({spec.model_id for spec in specs})
        spec = specs[0]
        kind = str(spec.settings.get("model_catalog_kind", "") or "").strip()
        now = time.monotonic()
        cached = self._model_catalog_cache.get(provider)
        if cached is not None and not force_refresh and (now - cached[0]) < 10.0:
            result = deepcopy(cached[1])
            result["source"] = "cache"
            return result

        default_for_provider = default_model if provider == default_provider else (registered[0] if registered else "")
        if kind == "ollama_tags_local_v1":
            try:
                from automation_studio.integrations.ollama_model_catalog import fetch_local_ollama_model_catalog

                timeout_ms = int(spec.settings.get("model_catalog_timeout_ms", 2500) or 2500)
                entries = fetch_local_ollama_model_catalog(
                    spec.settings.get("api_base_url", ""),
                    timeout_s=max(0.25, min(10.0, timeout_ms / 1000.0)),
                )
                models = [str(item.get("model_id", "") or "") for item in entries if str(item.get("model_id", "") or "").strip()]
                result = {
                    "schema": "resident_consultation_model_catalog_v0_2",
                    "provider_id": provider,
                    "models": models,
                    "model_entries": deepcopy(entries),
                    "registered_model_ids": registered,
                    "default_model_id": default_for_provider,
                    "source": "ollama_api_tags_plus_show",
                    "ok": True,
                    "error": "",
                    "editable_model_id": False,
                    "capability_discovery": True,
                    "visual_admission_fail_closed": True,
                    "execution_authority": False,
                    "model_invocation_performed": False,
                }
                self._model_catalog_cache[provider] = (now, deepcopy(result))
                return result
            except Exception as exc:
                detailed_error = f"{type(exc).__name__}: {exc}"[:1000]
                # Keep identity discovery usable even if `/api/show` capability
                # enrichment fails. Visual admission remains fail-closed because
                # these entries have unknown capabilities.
                try:
                    from automation_studio.integrations.ollama_model_catalog import fetch_local_ollama_model_ids

                    timeout_ms = int(spec.settings.get("model_catalog_timeout_ms", 2500) or 2500)
                    identity_models = fetch_local_ollama_model_ids(
                        spec.settings.get("api_base_url", ""),
                        timeout_s=max(0.25, min(10.0, timeout_ms / 1000.0)),
                    )
                    entries = [self._unknown_model_entry(item, source="ollama_api_tags_capability_unknown") for item in identity_models]
                    result = {
                        "schema": "resident_consultation_model_catalog_v0_2",
                        "provider_id": provider,
                        "models": identity_models,
                        "model_entries": entries,
                        "registered_model_ids": registered,
                        "default_model_id": default_for_provider,
                        "source": "ollama_api_tags_capability_unknown",
                        "ok": True,
                        "error": detailed_error,
                        "editable_model_id": False,
                        "capability_discovery": True,
                        "visual_admission_fail_closed": True,
                        "execution_authority": False,
                        "model_invocation_performed": False,
                    }
                    self._model_catalog_cache[provider] = (now, deepcopy(result))
                    return result
                except Exception as identity_exc:
                    entries = [self._unknown_model_entry(item, source="registry_fallback") for item in registered]
                    result = {
                        "schema": "resident_consultation_model_catalog_v0_2",
                        "provider_id": provider,
                        "models": registered,
                        "model_entries": entries,
                        "registered_model_ids": registered,
                        "default_model_id": default_for_provider,
                        "source": "registry_fallback",
                        "ok": False,
                        "error": f"{detailed_error}; identity_fallback={type(identity_exc).__name__}: {identity_exc}"[:1000],
                        "editable_model_id": False,
                        "capability_discovery": True,
                        "visual_admission_fail_closed": True,
                        "execution_authority": False,
                        "model_invocation_performed": False,
                    }
                    self._model_catalog_cache[provider] = (now, deepcopy(result))
                    return result

        entries = [self._unknown_model_entry(item) for item in registered]
        result = {
            "schema": "resident_consultation_model_catalog_v0_2",
            "provider_id": provider,
            "models": registered,
            "model_entries": entries,
            "registered_model_ids": registered,
            "default_model_id": default_for_provider,
            "source": "registry",
            "ok": True,
            "error": "",
            "editable_model_id": False,
            "capability_discovery": False,
            "visual_admission_fail_closed": False,
            "execution_authority": False,
            "model_invocation_performed": False,
        }
        self._model_catalog_cache[provider] = (now, deepcopy(result))
        return result

    def model_capability(self, provider_id: str, model_id: str) -> dict[str, Any]:
        provider = str(provider_id or "").strip()
        model = str(model_id or "").strip()
        specs = self._provider_specs(provider)
        if not provider or not model or not specs:
            raise RuntimeError(f"{CONSULTATION_PROVIDER_UNAVAILABLE}:{provider}:{model}")
        kind = str(specs[0].settings.get("model_catalog_kind", "") or "").strip()
        if not kind:
            # Historical/custom exact providers predate typed capability catalogs.
            # Preserve them; only catalog-backed providers are capability-admitted.
            return {
                **self._unknown_model_entry(model, source="provider_registry_legacy_untyped"),
                "provider_id": provider,
                "visual_admission_enforced": False,
                "visual_admitted": True,
                "visual_admission_reason": "provider_has_no_capability_catalog",
            }
        catalog = self.model_catalog(provider)
        entry = next((dict(item) for item in list(catalog.get("model_entries", []) or []) if isinstance(item, Mapping) and str(item.get("model_id", "") or "") == model), None)
        if entry is None:
            raise RuntimeError(f"{CONSULTATION_PROVIDER_UNAVAILABLE}:{provider}:{model}")
        known = bool(entry.get("capabilities_known", False))
        vision = bool(entry.get("supports_vision", False))
        return {
            **entry,
            "provider_id": provider,
            "visual_admission_enforced": True,
            "visual_admitted": bool(known and vision),
            "visual_admission_reason": "vision_supported" if known and vision else ("vision_not_supported" if known else "capability_unknown"),
        }


    def _resolve_spec(self, provider_id: str, model_id: str) -> ResidentConsultationProviderSpec | None:
        provider = str(provider_id or "").strip()
        model = str(model_id or "").strip()
        exact = self._specs.get((provider, model))
        if exact is not None:
            return exact
        if not self._valid_model_id(model):
            return None
        candidates = [
            spec
            for (registered_provider, _registered_model), spec in self._specs.items()
            if registered_provider == provider and bool(spec.settings.get("allow_model_override", False))
        ]
        if len(candidates) != 1:
            return None
        candidate = candidates[0]
        if str(candidate.settings.get("model_catalog_kind", "") or "").strip():
            catalog = self.model_catalog(provider)
            if catalog.get("ok") is not True or model not in set(catalog.get("models", []) or []):
                return None
        return replace(candidate, model_id=model)

    def _env(self, spec: ResidentConsultationProviderSpec) -> dict[str, str]:
        base = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR"}
        names = base | set(spec.env_allowlist)
        env = {name: value for name in names if (value := os.environ.get(name)) is not None}
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["AUTOMATION_STUDIO_RESIDENT_CONSULTATION_PROVIDER_CHILD"] = "1"
        return env

    def _validate_artifact(self, artifact: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(artifact)
        path_text = str(data.get("path", "") or "")
        sha = str(data.get("sha256", "") or "").lower()
        if not path_text or len(sha) != 64 or data.get("mime_type") != "image/png" or data.get("ephemeral") is not True:
            raise ValueError(CONSULTATION_VISUAL_ARTIFACT_INVALID)
        path = Path(path_text).resolve(strict=True)
        if not _is_within(path, self.visual_root):
            raise ValueError(CONSULTATION_VISUAL_ARTIFACT_INVALID)
        expires = int(data.get("expires_at_ms", 0) or 0)
        if expires <= int(self._now_ms()):
            raise ValueError(CONSULTATION_VISUAL_ARTIFACT_INVALID)
        size = path.stat().st_size
        if size < 1 or size > 32 * 1024 * 1024 or int(data.get("byte_size", size) or size) != size:
            raise ValueError(CONSULTATION_VISUAL_ARTIFACT_INVALID)
        if _sha256_file(path).lower() != sha:
            raise ValueError(CONSULTATION_VISUAL_ARTIFACT_INVALID)
        return {"path": str(path), "sha256": sha, "byte_size": size, "mime_type": "image/png", "width": int(data.get("width", 0) or 0), "height": int(data.get("height", 0) or 0), "artifact_id": str(data.get("artifact_id", "") or ""), "role": str(data.get("role", "desktop_full") or "desktop_full")[:128], "source_region_screen": deepcopy(_mapping(data.get("source_region_screen")))}

    @staticmethod
    def _parse_result(payload: Any, *, spec: ResidentConsultationProviderSpec, request_id: str) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("CONSULTATION_PROVIDER_RESULT_NOT_OBJECT")
        data = dict(payload)
        allowed = {"schema", "ok", "provider_id", "model_id", "request_id", "answer", "observations", "inferences", "uncertainty", "needs_clarification", "requested_evidence", "evidence_used", "finish_reason", "tool_call_count", "direct_execution", "side_effect_performed", "error_code", "detail"}
        if set(data) - allowed:
            raise ValueError("CONSULTATION_PROVIDER_RESULT_ADDITIONAL_FIELDS")
        if data.get("schema") != RESIDENT_CONSULTATION_RESULT_SCHEMA:
            raise ValueError("CONSULTATION_PROVIDER_RESULT_SCHEMA_INVALID")
        if str(data.get("provider_id", "") or "") != spec.provider_id or str(data.get("model_id", "") or "") != spec.model_id or str(data.get("request_id", "") or "") != request_id:
            raise ValueError("CONSULTATION_PROVIDER_RESULT_IDENTITY_MISMATCH")
        if int(data.get("tool_call_count", 0) or 0) != 0 or data.get("direct_execution") is not False or data.get("side_effect_performed") is not False:
            raise ValueError("CONSULTATION_PROVIDER_RESULT_AUTHORITY_VIOLATION")
        observations = data.get("observations", [])
        inferences = data.get("inferences", [])
        requested_evidence = data.get("requested_evidence", [])
        evidence_used = data.get("evidence_used", [])
        if not isinstance(observations, list) or any(not isinstance(item, str) for item in observations):
            raise ValueError("CONSULTATION_PROVIDER_RESULT_OBSERVATIONS_INVALID")
        if not isinstance(inferences, list) or any(not isinstance(item, str) for item in inferences):
            raise ValueError("CONSULTATION_PROVIDER_RESULT_INFERENCES_INVALID")
        if not isinstance(requested_evidence, list) or any(not isinstance(item, str) for item in requested_evidence):
            raise ValueError("CONSULTATION_PROVIDER_RESULT_REQUESTED_EVIDENCE_INVALID")
        if not isinstance(evidence_used, list) or any(not isinstance(item, str) for item in evidence_used):
            raise ValueError("CONSULTATION_PROVIDER_RESULT_EVIDENCE_USED_INVALID")
        return {
            "schema": RESIDENT_CONSULTATION_RESULT_SCHEMA,
            "ok": bool(data.get("ok", False)),
            "provider_id": spec.provider_id,
            "model_id": spec.model_id,
            "request_id": request_id,
            "answer": _bounded_text(data.get("answer"), 16_000),
            "observations": [_bounded_text(item, 1_000) for item in observations[:12]],
            "inferences": [_bounded_text(item, 1_000) for item in inferences[:12]],
            "uncertainty": _bounded_text(data.get("uncertainty"), 2_000),
            "needs_clarification": bool(data.get("needs_clarification", False)),
            "requested_evidence": [_bounded_text(item, 256) for item in requested_evidence[:8]],
            "evidence_used": [_bounded_text(item, 128) for item in evidence_used[:8]],
            "finish_reason": _bounded_text(data.get("finish_reason"), 256),
            "tool_call_count": 0,
            "direct_execution": False,
            "side_effect_performed": False,
            "error_code": _bounded_text(data.get("error_code"), 256),
            "detail": _bounded_text(data.get("detail"), 2_000),
        }

    def invoke(self, *, request_id: str, provider_id: str, model_id: str, request: Mapping[str, Any], artifact: Mapping[str, Any] | None = None, artifacts: Sequence[Mapping[str, Any]] | None = None, timeout_ms: int) -> dict[str, Any]:
        if self.registry is None:
            raise RuntimeError(f"{CONSULTATION_PROVIDER_UNAVAILABLE}:{self.registry_error}")
        spec = self._resolve_spec(provider_id, model_id)
        if spec is None:
            raise RuntimeError(f"{CONSULTATION_PROVIDER_UNAVAILABLE}:{provider_id}:{model_id}")
        request_data = deepcopy(dict(request))
        if bool(request_data.get("visual_context_used", False)):
            capability = self.model_capability(spec.provider_id, spec.model_id)
            if bool(capability.get("visual_admission_enforced", False)) and not bool(capability.get("visual_admitted", False)):
                raise RuntimeError(
                    f"{CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED}:{spec.provider_id}:{spec.model_id}:"
                    f"{capability.get('visual_admission_reason', 'capability_unknown')}"
                )
        timeout = max(1000, min(MAX_CONSULTATION_TIMEOUT_MS, int(timeout_ms)))
        safe_artifact: dict[str, Any] = {}
        safe_artifacts: list[dict[str, Any]] = []
        if isinstance(artifact, Mapping) and artifact:
            safe_artifact = self._validate_artifact(artifact)
            raw_artifacts = list(artifacts or []) or [artifact]
            seen: set[str] = set()
            for item in raw_artifacts[:3]:
                safe = self._validate_artifact(item)
                aid = str(safe.get("artifact_id", "") or "")
                if aid and aid in seen:
                    continue
                if aid:
                    seen.add(aid)
                safe_artifacts.append(safe)
            if not safe_artifacts:
                safe_artifacts = [safe_artifact]
            if str(safe_artifacts[0].get("artifact_id", "")) != str(safe_artifact.get("artifact_id", "")):
                safe_artifacts.insert(0, safe_artifact)
                safe_artifacts = safe_artifacts[:3]
        encoded_context = json.dumps(request_data.get("context", {}), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded_context) > MAX_PROVIDER_CONTEXT_BYTES:
            raise ValueError("CONSULTATION_PROVIDER_CONTEXT_TOO_LARGE")
        envelope = {
            "schema": RESIDENT_CONSULTATION_WORKER_REQUEST_SCHEMA,
            "provider_id": spec.provider_id,
            "model_id": spec.model_id,
            "request": request_data,
            "visual_artifact": safe_artifact,
            "visual_artifacts": safe_artifacts,
            "settings": deepcopy(dict(spec.settings)),
            "authority": {"tools": False, "direct_execution": False, "input": False, "shell": False, "runner": False, "runtime_plan": False, "blueprint_mutation": False},
        }
        stdin_bytes = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        process = subprocess.Popen(list(spec.argv(self.project_root)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=spec.cwd(self.project_root), env=self._env(spec))
        containment = attach_process_to_parent_lifetime(process, required_on_windows=True)
        active = _ActiveWorker(request_id=request_id, process=process, spec=spec, containment=containment)
        with self._lock:
            self._active[request_id] = active
            self._counters["started"] += 1
        try:
            try:
                stdout, stderr = process.communicate(input=stdin_bytes, timeout=timeout / 1000.0)
            except subprocess.TimeoutExpired:
                with self._lock:
                    self._counters["timed_out"] += 1
                self._terminate(active, "consultation_timeout")
                raise TimeoutError(CONSULTATION_PROVIDER_TIMEOUT)
            if active.cancel_reason:
                with self._lock:
                    self._counters["cancelled"] += 1
                raise RuntimeError(f"CONSULTATION_PROVIDER_CANCELLED:{active.cancel_reason}")
            if process.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace")[-2000:]
                with self._lock:
                    self._counters["failed"] += 1
                    self._last_error = detail
                raise RuntimeError(f"{CONSULTATION_PROVIDER_FAILED}:{detail or process.returncode}")
            if len(stdout) > spec.max_output_bytes:
                raise RuntimeError("CONSULTATION_PROVIDER_OUTPUT_TOO_LARGE")
            try:
                payload = json.loads(stdout.decode("utf-8"))
                result = self._parse_result(payload, spec=spec, request_id=request_id)
                if request_data.get("diagnose_visual_input") is True and result.get("ok") is True:
                    result["visual_input_diagnostics"] = self._validate_visual_input_diagnostics(
                        result["detail"], request_id=request_id, model_id=spec.model_id, artifacts=safe_artifacts,
                    )
            except Exception as exc:
                with self._lock:
                    self._counters["protocol_failed"] += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                raise
            with self._lock:
                self._counters["completed"] += 1
            return result
        finally:
            if containment is not None:
                containment.close()
            with self._lock:
                self._active.pop(request_id, None)

    @staticmethod
    def _validate_visual_input_diagnostics(detail: str, *, request_id: str, model_id: str,
                                           artifacts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        trace = json.loads(detail)
        if (not isinstance(trace, dict) or trace.get("schema") != "resident_visual_input_trace_v1"
                or trace.get("request_id") != request_id or trace.get("model_id") != model_id
                or trace.get("response_model") not in {model_id, "UNKNOWN"}
                or trace.get("last_role") != "user" or trace.get("http_call_count") != 1
                or trace.get("image_count") != len(artifacts)
                or not isinstance(trace.get("images"), list) or len(trace["images"]) != len(artifacts)):
            raise ValueError("CONSULTATION_VISUAL_DIAGNOSTIC_INVALID")
        images = []
        for actual, expected in zip(trace["images"], artifacts):
            if (not isinstance(actual, dict) or actual.get("png_sha256") != expected["sha256"]
                    or actual.get("sent_png_sha256") != expected["sha256"]
                    or any(actual.get(k) != expected[k] for k in ("width", "height", "byte_size"))):
                raise ValueError("CONSULTATION_VISUAL_DIAGNOSTIC_IMAGE_MISMATCH")
            images.append({k: actual.get(k) for k in (
                "png_sha256", "sent_png_sha256", "width", "height", "byte_size", "png_bit_depth", "png_color_type",
            )})
        return {
            "schema": trace["schema"], "verified": True, "request_id": request_id, "model_id": model_id,
            "response_model": trace["response_model"], "image_count": len(images), "images": images,
            "http_call_count": 1,
            **{k: trace.get(k) if type(trace.get(k)) is int and 0 <= trace[k] <= 1_000_000 else None
               for k in ("prompt_eval_count", "eval_count")},
        }

    def _terminate(self, active: _ActiveWorker, reason: str) -> None:
        active.cancel_reason = active.cancel_reason or str(reason)
        process = active.process
        if process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=max(0.025, active.spec.termination_grace_ms / 1000.0))
            return
        except Exception:
            pass
        try:
            process.kill()
            process.wait(timeout=0.5)
        except Exception:
            pass

    def cancel(self, request_id: str, reason: str = "user_cancelled") -> bool:
        request = str(request_id or "").strip()
        if not request:
            return False
        with self._lock:
            active = self._active.get(request)
        if active is None:
            return False
        self._terminate(active, reason)
        return True

    def cancel_all(self, reason: str = "resident_shutdown") -> int:
        with self._lock:
            items = list(self._active.values())
        for item in items:
            self._terminate(item, reason)
        return len(items)

    def health(self) -> dict[str, Any]:
        with self._lock:
            default_provider, default_model = self.default_identity()
            return {
                "schema": "resident_consultation_provider_host_health_v0_1",
                "contract": RESIDENT_CONSULTATION_CONTRACT,
                "registry_path": self.registry_path,
                "registry_ready": self.registry is not None,
                "registry_error": self.registry_error,
                "default_provider_id": default_provider,
                "default_model_id": default_model,
                "registered_identities": [{"provider_id": p, "model_id": m} for p, m in sorted(self._specs)],
                "providers": [
                    {
                        "provider_id": provider_id,
                        "registered_model_ids": sorted({model_id for p, model_id in self._specs if p == provider_id}),
                        "allow_model_override": any(
                            bool(spec.settings.get("allow_model_override", False))
                            for (p, _model), spec in self._specs.items()
                            if p == provider_id
                        ),
                        "model_catalog_kind": next((
                            str(spec.settings.get("model_catalog_kind", "") or "")
                            for (p, _model), spec in self._specs.items() if p == provider_id
                        ), ""),
                        "model_catalog_supported": any(
                            bool(str(spec.settings.get("model_catalog_kind", "") or "").strip())
                            for (p, _model), spec in self._specs.items() if p == provider_id
                        ),
                    }
                    for provider_id in sorted({p for p, _m in self._specs})
                ],
                "active_worker_count": len(self._active),
                "started_count": self._counters["started"],
                "completed_count": self._counters["completed"],
                "timeout_count": self._counters["timed_out"],
                "cancelled_count": self._counters["cancelled"],
                "failure_count": self._counters["failed"],
                "protocol_failure_count": self._counters["protocol_failed"],
                "last_error": self._last_error,
                "process_isolation": True,
                "one_process_per_request": True,
                "tool_authority": False,
                "direct_execution": False,
                "input_authority": False,
                "shell_authority": False,
                "runner_authority": False,
                "runtime_plan_generation_authority": False,
                "blueprint_mutation_authority": False,
            }


class ResidentConsultationService:
    def __init__(self, visual_context_service: Any, provider_host: ResidentConsultationProviderHost, *, now_ms: NowMs | None = None) -> None:
        self._visual = visual_context_service
        self._providers = provider_host
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.Lock()
        self._active: dict[str, Any] = {}
        self._last: dict[str, Any] = {}
        self._cancel_requested: dict[str, str] = {}

    def health(self) -> dict[str, Any]:
        with self._lock:
            active = deepcopy(self._active)
            last = deepcopy(self._last)
        return {
            "schema": RESIDENT_CONSULTATION_SERVICE_SCHEMA,
            "contract": RESIDENT_CONSULTATION_CONTRACT,
            "active": bool(active),
            "active_request_id": str(active.get("request_id", "") or ""),
            "active_user_text": _bounded_text(active.get("user_text"), 512),
            "stage": str(active.get("stage", "") or ""),
            "provider_id": str(active.get("provider_id", "") or last.get("provider_id", "") or ""),
            "model_id": str(active.get("model_id", "") or last.get("model_id", "") or ""),
            "last": last,
            "provider_host": self._providers.health(),
            "hidden_queue": False,
            "model_execution_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_generation_authority": False,
            "shell_authority": False,
        }

    def _set_active(self, request_id: str, **values: Any) -> None:
        with self._lock:
            if self._active and self._active.get("request_id") != request_id:
                raise RuntimeError(CONSULTATION_BUSY)
            self._active = {"request_id": request_id, **deepcopy(values)}

    def _cancel_reason(self, request_id: str) -> str:
        with self._lock:
            return str(self._cancel_requested.get(str(request_id), "") or "")

    def _raise_if_cancelled(self, request_id: str) -> None:
        reason = self._cancel_reason(request_id)
        if reason:
            raise RuntimeError(f"{CONSULTATION_PROVIDER_CANCELLED}:{reason}")

    def cancel_active(self, *, reason: str = "user_cancelled") -> dict[str, Any]:
        reason_text = _bounded_text(reason, 256).strip() or "user_cancelled"
        with self._lock:
            request_id = str(self._active.get("request_id", "") or "")
            if not request_id:
                return {
                    "cancel_requested": False,
                    "request_id": "",
                    "provider_worker_terminated": False,
                    "reason": "no_active_consultation",
                    "execution_authority": False,
                }
            self._cancel_requested[request_id] = reason_text
        terminated = self._providers.cancel(request_id, reason_text)
        return {
            "cancel_requested": True,
            "request_id": request_id,
            "provider_worker_terminated": bool(terminated),
            "reason": reason_text,
            "execution_authority": False,
        }

    def model_catalog(self, *, provider_id: str = "", force_refresh: bool = False) -> dict[str, Any]:
        return self._providers.model_catalog(provider_id, force_refresh=force_refresh)

    def consult(
        self,
        *,
        user_text: str,
        locale: str = "zh-CN",
        conversation_history: Sequence[Mapping[str, Any]] | None = None,
        provider_id: str = "",
        model_id: str = "",
        timeout_ms: int = DEFAULT_CONSULTATION_TIMEOUT_MS,
        recent_limit: int = 6,
        window_lease: Any = None,
        admission_check: Callable[[], None] | None = None,
        local_resource_endpoint: str | None = None,
        diagnose_visual_input: bool = False,
        expected_capture_policy: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if type(diagnose_visual_input) is not bool or (diagnose_visual_input and window_lease is None):
            raise ValueError("CONSULTATION_BOUND_WINDOW_DIAGNOSTIC_REQUIRED")
        text = _bounded_text(user_text, MAX_USER_TEXT).strip()
        if not text:
            raise ValueError("CONSULTATION_USER_TEXT_REQUIRED")
        locale_text = _bounded_text(locale, 64).strip() or "zh-CN"
        history = _sanitize_history(list(conversation_history or []))
        request_id = f"resident.consult.{uuid.uuid4().hex}"
        default_provider, default_model = self._providers.default_identity()
        selected_provider = str(provider_id or default_provider).strip()
        selected_model = str(model_id or default_model).strip()
        if local_resource_endpoint is not None:
            selected_provider = self._providers.local_provider_for_resource(local_resource_endpoint,selected_model)
        self._set_active(request_id, user_text=text, stage="PREPARING_CONTEXT", provider_id=selected_provider, model_id=selected_model, started_at_ms=int(self._now_ms()))
        started = time.monotonic()
        try:
            if admission_check is not None:
                admission_check()
            use_visual = window_lease is not None or consultation_visual_context_required(text)
            if use_visual:
                capability_fn = getattr(self._providers, "model_capability", None)
                if callable(capability_fn):
                    capability = dict(capability_fn(selected_provider, selected_model) or {})
                    if bool(capability.get("visual_admission_enforced", False)) and not bool(capability.get("visual_admitted", False)):
                        reason = str(capability.get("visual_admission_reason", "capability_unknown") or "capability_unknown")
                        elapsed = max(0, int((time.monotonic() - started) * 1000))
                        response = {
                            "schema": "resident_consultation_response_v0_1",
                            "contract": RESIDENT_CONSULTATION_CONTRACT,
                            "ok": False,
                            "reason": CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED,
                            "detail": f"selected model cannot accept visual evidence: {selected_provider}/{selected_model} ({reason})",
                            "request_id": request_id,
                            "provider_id": selected_provider,
                            "model_id": selected_model,
                            "answer": "",
                            "observations": [],
                            "inferences": [],
                            "uncertainty": "",
                            "needs_clarification": False,
                            "requested_evidence": [],
                            "evidence_used": [],
                            "elapsed_ms": elapsed,
                            "visual_context_used": False,
                            "visual_requested": True,
                            "visual_capability": deepcopy(capability),
                            "visual_artifact_id": "",
                            "visual_artifact_ids": [],
                            "visual_evidence_roles": [],
                            "foreground_target": {},
                            "source_frame_id": "",
                            "model_execution_authority": False,
                            "direct_input_authority": False,
                            "direct_runner_authority": False,
                            "runtime_plan_generation_authority": False,
                            "shell_authority": False,
                        }
                        with self._lock:
                            self._last = {
                                "request_id": request_id,
                                "provider_id": selected_provider,
                                "model_id": selected_model,
                                "ok": False,
                                "reason": CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED,
                                "elapsed_ms": elapsed,
                                "completed_at_ms": int(self._now_ms()),
                            }
                        return response
            context = self._visual.consultation_context(
                user_text=text,
                recent_limit=max(1, min(12, int(recent_limit))),
                include_visual=use_visual,
                refresh_visual=use_visual,
                **({"window_lease":window_lease} if window_lease is not None else {}),
            )
            self._raise_if_cancelled(request_id)
            if admission_check is not None:
                admission_check()
            visual = _mapping(context.get("visual"))
            artifact = _mapping(visual.get("artifact")) if use_visual else {}
            artifacts_value = visual.get("artifacts", []) if use_visual else []
            artifacts = [dict(item) for item in artifacts_value if isinstance(item, Mapping)] if isinstance(artifacts_value, list) else []
            if use_visual and not artifact:
                raise RuntimeError(CONSULTATION_CONTEXT_FAILED)
            if use_visual and not artifacts:
                artifacts = [artifact]
            manifest = _mapping(artifact.get("source_frame_manifest"))
            if expected_capture_policy and manifest.get("backend_id") != expected_capture_policy.get("provider_id"):
                raise RuntimeError("CONVERSATION_CAPTURE_BACKEND_POLICY_MISMATCH")
            provider_context = _provider_context_projection(context) if use_visual else {
                "schema": "resident_consultation_provider_context_v0_2",
                "visual_context_used": False,
                "execution_authority": False,
                "raw_pixel_payload_in_prompt": False,
            }
            self._set_active(request_id, user_text=text, stage="WAITING_FOR_PROVIDER", provider_id=selected_provider, model_id=selected_model, started_at_ms=int(self._now_ms()), artifact_id=str(artifact.get("artifact_id", "") or ""))
            result = self._providers.invoke(
                request_id=request_id,
                provider_id=selected_provider,
                model_id=selected_model,
                request={
                    "schema": "resident_consultation_request_v0_1",
                    "request_id": request_id,
                    "user_text": text,
                    "locale": locale_text,
                    "conversation_history": history,
                    "context": provider_context,
                    "visual_context_used": use_visual,
                    **({"diagnose_visual_input": True} if diagnose_visual_input else {}),
                    "timeout_ms": max(1000, min(MAX_CONSULTATION_TIMEOUT_MS, int(timeout_ms))),
                },
                artifact=artifact,
                artifacts=artifacts,
                timeout_ms=timeout_ms,
            )
            self._raise_if_cancelled(request_id)
            if admission_check is not None:
                admission_check()
            elapsed = max(0, int((time.monotonic() - started) * 1000))
            response = {
                "schema": "resident_consultation_response_v0_1",
                "contract": RESIDENT_CONSULTATION_CONTRACT,
                "ok": bool(result.get("ok", False)),
                "reason": CONSULTATION_OK if result.get("ok") else str(result.get("error_code") or CONSULTATION_PROVIDER_FAILED),
                "request_id": request_id,
                "provider_id": selected_provider,
                "model_id": selected_model,
                "answer": str(result.get("answer", "") or ""),
                "observations": list(result.get("observations", []) or []),
                "inferences": list(result.get("inferences", []) or []),
                "uncertainty": str(result.get("uncertainty", "") or ""),
                "needs_clarification": bool(result.get("needs_clarification", False)),
                "requested_evidence": list(result.get("requested_evidence", []) or []),
                "evidence_used": list(result.get("evidence_used", []) or []),
                "elapsed_ms": elapsed,
                "visual_context_used": bool(use_visual),
                "visual_requested": bool(use_visual),
                "visual_artifact_id": str(artifact.get("artifact_id", "") or ""),
                "visual_artifact_ids": [str(item.get("artifact_id", "") or "") for item in artifacts],
                "visual_evidence_roles": [str(item.get("role", "") or "") for item in artifacts],
                "foreground_target": deepcopy(_mapping(context.get("foreground")).get("target", {})),
                "source_frame_id": str(_mapping(artifact.get("source_frame_manifest")).get("frame_id", "") or ""),
                "evidence_created_at_ms": int(artifact.get("created_at_ms",0) or 0),
                "capture_provenance": deepcopy(_mapping(manifest.get("capture_provenance"))),
                "client_crop_screen": deepcopy(_mapping(artifact.get("source_region_screen"))),
                "client_crop_frame": deepcopy(_mapping(artifact.get("source_region_frame"))),
                "model_execution_authority": False,
                "direct_input_authority": False,
                "direct_runner_authority": False,
                "runtime_plan_generation_authority": False,
                "shell_authority": False,
            }
            with self._lock:
                self._last = {"request_id": request_id, "provider_id": selected_provider, "model_id": selected_model, "ok": bool(response["ok"]), "elapsed_ms": elapsed, "completed_at_ms": int(self._now_ms())}
                if diagnose_visual_input and result.get("visual_input_diagnostics", {}).get("verified") is True:
                    diagnostic = {"request_id":request_id,"provider_id":selected_provider,"model_id":selected_model,
                        "source_frame_id":response["source_frame_id"], "evidence_created_at_ms":response["evidence_created_at_ms"],
                        "artifact_id":artifact["artifact_id"],"artifact_sha256":artifact["sha256"],
                        "source_frame_manifest":deepcopy(artifact.get("source_frame_manifest",{})),
                        "source_region_screen":deepcopy(artifact.get("source_region_screen",{})),
                        "source_region_frame":deepcopy(artifact.get("source_region_frame",{})),
                        "worker":result["visual_input_diagnostics"]}
                    self._last["visual_input_diagnostic"] = diagnostic
                    # Only the explicitly opted-in local UI receives the existing
                    # ephemeral PNG descriptor. Health/log metadata has no path/pixels.
                    response["visual_input_diagnostic"] = {**diagnostic,"artifact":deepcopy(artifact)}
            return response
        finally:
            with self._lock:
                if self._active.get("request_id") == request_id:
                    self._active = {}
                self._cancel_requested.pop(request_id, None)

    def close(self, *, timeout_s: float = 0.5) -> None:
        self._providers.cancel_all("resident_consultation_service_close")
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while self._providers.health().get("active_worker_count", 0) and time.monotonic() < deadline:
            time.sleep(0.01)


__all__ = [
    "RESIDENT_CONSULTATION_PROVIDER_REGISTRY_SCHEMA",
    "RESIDENT_CONSULTATION_WORKER_REQUEST_SCHEMA",
    "RESIDENT_CONSULTATION_RESULT_SCHEMA",
    "RESIDENT_CONSULTATION_SERVICE_SCHEMA",
    "RESIDENT_CONSULTATION_CONTRACT",
    "RESIDENT_CONSULTATION_PROVIDER_REGISTRY_ENV",
    "DEFAULT_CONSULTATION_TIMEOUT_MS",
    "CONSULTATION_OK",
    "CONSULTATION_BUSY",
    "CONSULTATION_PROVIDER_UNAVAILABLE",
    "CONSULTATION_PROVIDER_CANCELLED",
    "CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED",
    "consultation_visual_context_required",
    "ResidentConsultationProviderSpec",
    "ResidentConsultationProviderRegistry",
    "ResidentConsultationProviderHost",
    "ResidentConsultationService",
]
