from __future__ import annotations

"""HD1 durable evidence boundary for explicit human demonstrations.

This module records only bounded evidence that a human demonstration occurred:
ordered raw input observations, fresh SceneState snapshots, timing/correlation
metadata, and optional content-addressed artifact references.

It deliberately does *not* segment episodes, induce capabilities, mutate the
Learned Capability Registry, create/materialize Blueprints, submit RuntimePlans,
invoke the Runner, observe global input by itself, or dispatch input.

Raw human input is evidence, not capability truth.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from typing import Any, Mapping

from automation_studio.identity_memory_repository import (
    AUTOMATION_STUDIO_DATA_ROOT_ENV,
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    deep_freeze,
    sha256_payload,
    stable_text,
    state_hash,
    validate_identifier,
    validate_json_value,
)


HUMAN_DEMONSTRATION_EPISODE_SCHEMA = "human_demonstration_episode_evidence_v0_1"
HUMAN_DEMONSTRATION_EPISODE_CONTRACT = (
    "host_owned_bounded_human_demonstration_raw_input_and_fresh_scenestate_evidence_"
    "episode_not_capability_no_segmentation_no_induction_no_promotion_no_runtime_or_input_authority_v0_1"
)
HUMAN_DEMONSTRATION_STATE_SCHEMA = "human_demonstration_episode_state_v0_1"
HUMAN_DEMONSTRATION_STATE_CONTRACT = (
    "append_only_immutable_episode_evidence_atomic_cas_relocatable_no_capability_or_runtime_authority_v0_1"
)
HUMAN_DEMONSTRATION_LOCATION_SCHEMA = "human_demonstration_repository_location_v0_1"
HUMAN_DEMONSTRATION_LOCATION_CONTRACT = (
    "explicit_relocatable_human_demonstration_root_with_application_data_fallback_v0_1"
)
HUMAN_DEMONSTRATION_ROOT_ENV = "AUTOMATION_STUDIO_HUMAN_DEMONSTRATION_ROOT"
HUMAN_DEMONSTRATION_FILENAME = "human_demonstration_episodes_v1.json"

HUMAN_DEMONSTRATION_SOURCE_KINDS = frozenset({
    "resident_supervised_human_demonstration",
    "manual_import",
    "replay_import",
})
HUMAN_INPUT_DEVICES = frozenset({"keyboard", "mouse"})
HUMAN_INPUT_ACTIONS = frozenset({
    "key_down", "key_up",
    "mouse_move", "mouse_down", "mouse_up", "mouse_wheel",
})
SCENE_ANCHOR_PHASES = frozenset({"before", "during", "after"})

DEFAULT_MAX_RECORDS = 10_000
DEFAULT_MAX_INPUT_EVENTS = 20_000
DEFAULT_MAX_SCENE_ANCHORS = 2_048
DEFAULT_MAX_EPISODE_DURATION_MS = 60 * 60 * 1000
DEFAULT_MAX_EPISODE_BYTES = 16 * 1024 * 1024


class HumanDemonstrationEvidenceError(IdentityMemoryRepositoryError):
    pass


@dataclass(frozen=True, slots=True)
class HumanDemonstrationRepositoryLocation:
    root: str
    source: str
    relocatable: bool
    os_fallback: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": HUMAN_DEMONSTRATION_LOCATION_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_LOCATION_CONTRACT,
            "root": self.root,
            "source": self.source,
            "relocatable": self.relocatable,
            "os_fallback": self.os_fallback,
            "human_demonstration_root_env": HUMAN_DEMONSTRATION_ROOT_ENV,
            "application_data_root_env": AUTOMATION_STUDIO_DATA_ROOT_ENV,
            "automatic_drive_guessing": False,
        }


def resolve_human_demonstration_repository_location() -> HumanDemonstrationRepositoryLocation:
    explicit = stable_text(os.environ.get(HUMAN_DEMONSTRATION_ROOT_ENV))
    if explicit:
        root = Path(explicit).expanduser().resolve(strict=False)
        return HumanDemonstrationRepositoryLocation(str(root), "human_demonstration_root_env", True, False)

    data_root = stable_text(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV))
    if data_root:
        root = Path(data_root).expanduser().resolve(strict=False) / "learned_knowledge" / "human_demonstration"
        return HumanDemonstrationRepositoryLocation(str(root), "application_data_root_env", True, False)

    if os.name == "nt":
        local = stable_text(os.environ.get("LOCALAPPDATA"))
        base = Path(local).expanduser().resolve(strict=False) if local else (Path.home() / "AppData" / "Local").resolve(strict=False)
        root = base / "AutomationStudio" / "learned_knowledge" / "human_demonstration"
        return HumanDemonstrationRepositoryLocation(str(root), "windows_localappdata_fallback", True, True)

    xdg = stable_text(os.environ.get("XDG_STATE_HOME"))
    base = Path(xdg).expanduser().resolve(strict=False) if xdg else (Path.home() / ".local" / "state").resolve(strict=False)
    root = base / "automation_studio" / "learned_knowledge" / "human_demonstration"
    return HumanDemonstrationRepositoryLocation(str(root), "xdg_state_fallback", True, True)


def default_human_demonstration_root() -> Path:
    return Path(resolve_human_demonstration_repository_location().root)


def _valid_sha256(value: Any) -> str:
    text = stable_text(value).lower()
    if not text.startswith("sha256:") or len(text) != 71:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SHA256_INVALID")
    try:
        int(text[7:], 16)
    except ValueError as exc:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SHA256_INVALID") from exc
    return text


def _bounded_text(value: Any, *, code: str, max_length: int = 512, allow_empty: bool = False) -> str:
    text = stable_text(value)
    if (not allow_empty and not text) or len(text) > max_length or any(ord(ch) < 32 for ch in text):
        raise HumanDemonstrationEvidenceError(code)
    return text


def _normalize_string_list(value: Any, *, code: str, max_items: int = 256) -> list[str]:
    if not isinstance(value, (list, tuple)) or len(value) > max_items:
        raise HumanDemonstrationEvidenceError(code)
    items: list[str] = []
    for item in value:
        items.append(_bounded_text(item, code=code, max_length=512))
    return list(dict.fromkeys(items))


def _normalize_input_event(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_EVENT_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {"sequence", "offset_ms", "device", "action", "control", "x", "y", "delta", "coordinate_space"}
    if set(data) - allowed:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_EVENT_ADDITIONAL_FIELD")
    sequence = data.get("sequence")
    offset_ms = data.get("offset_ms")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_SEQUENCE_INVALID")
    if isinstance(offset_ms, bool) or not isinstance(offset_ms, int) or offset_ms < 0:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_OFFSET_INVALID")
    device = stable_text(data.get("device"))
    action = stable_text(data.get("action"))
    if device not in HUMAN_INPUT_DEVICES:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_DEVICE_UNSUPPORTED")
    if action not in HUMAN_INPUT_ACTIONS:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_ACTION_UNSUPPORTED")
    if device == "keyboard" and action not in {"key_down", "key_up"}:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_DEVICE_ACTION_MISMATCH")
    if device == "mouse" and action in {"key_down", "key_up"}:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_DEVICE_ACTION_MISMATCH")

    control = _bounded_text(data.get("control"), code="HUMAN_DEMONSTRATION_INPUT_CONTROL_INVALID", max_length=128, allow_empty=True)
    result: dict[str, Any] = {
        "sequence": sequence,
        "offset_ms": offset_ms,
        "device": device,
        "action": action,
        "control": control,
    }
    for key in ("x", "y", "delta"):
        value = data.get(key)
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HumanDemonstrationEvidenceError(f"HUMAN_DEMONSTRATION_INPUT_{key.upper()}_INVALID")
            result[key] = value
    coordinate_space = stable_text(data.get("coordinate_space"))
    if coordinate_space:
        result["coordinate_space"] = _bounded_text(
            coordinate_space, code="HUMAN_DEMONSTRATION_INPUT_COORDINATE_SPACE_INVALID", max_length=128
        )
    return result


def _normalize_scene_anchor(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_ANCHOR_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {"sequence", "offset_ms", "phase", "scene_state_id", "scene_state", "scene_state_hash", "fresh"}
    if set(data) - allowed:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_ANCHOR_ADDITIONAL_FIELD")
    sequence = data.get("sequence")
    offset_ms = data.get("offset_ms")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_SEQUENCE_INVALID")
    if isinstance(offset_ms, bool) or not isinstance(offset_ms, int) or offset_ms < 0:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_OFFSET_INVALID")
    phase = stable_text(data.get("phase"))
    if phase not in SCENE_ANCHOR_PHASES:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_PHASE_UNSUPPORTED")
    scene_state_id = validate_identifier(data.get("scene_state_id"), code="HUMAN_DEMONSTRATION_SCENE_STATE_ID_INVALID")
    if data.get("fresh") is not True:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_STATE_NOT_FRESH")
    scene_state = validate_json_value(data.get("scene_state"), code="HUMAN_DEMONSTRATION_SCENE_STATE_JSON_INVALID")
    if not isinstance(scene_state, dict):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_STATE_OBJECT_REQUIRED")
    expected_hash = _valid_sha256(data.get("scene_state_hash"))
    actual_hash = sha256_payload(scene_state)
    if expected_hash != actual_hash:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_STATE_HASH_MISMATCH")
    return {
        "sequence": sequence,
        "offset_ms": offset_ms,
        "phase": phase,
        "scene_state_id": scene_state_id,
        "scene_state": scene_state,
        "scene_state_hash": expected_hash,
        "fresh": True,
    }


def make_scene_anchor(
    *,
    sequence: int,
    offset_ms: int,
    phase: str,
    scene_state_id: str,
    scene_state: Mapping[str, Any],
) -> dict[str, Any]:
    normalized_state = validate_json_value(dict(scene_state), code="HUMAN_DEMONSTRATION_SCENE_STATE_JSON_INVALID")
    if not isinstance(normalized_state, dict):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_STATE_OBJECT_REQUIRED")
    return _normalize_scene_anchor({
        "sequence": sequence,
        "offset_ms": offset_ms,
        "phase": phase,
        "scene_state_id": scene_state_id,
        "scene_state": normalized_state,
        "scene_state_hash": sha256_payload(normalized_state),
        "fresh": True,
    })


def _semantic_episode_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": HUMAN_DEMONSTRATION_EPISODE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_EPISODE_CONTRACT,
        "episode_id": stable_text(record.get("episode_id")),
        "session_id": stable_text(record.get("session_id")),
        "source_kind": stable_text(record.get("source_kind")),
        "started_at_ms": int(record.get("started_at_ms", 0) or 0),
        "ended_at_ms": int(record.get("ended_at_ms", 0) or 0),
        "duration_ms": int(record.get("duration_ms", 0) or 0),
        "environment_ref": stable_text(record.get("environment_ref")),
        "window_binding_ref": stable_text(record.get("window_binding_ref")),
        "correlation_refs": list(record.get("correlation_refs", []) or []),
        "artifact_hashes": list(record.get("artifact_hashes", []) or []),
        "input_events": deepcopy(list(record.get("input_events", []) or [])),
        "scene_anchors": deepcopy(list(record.get("scene_anchors", []) or [])),
    }


def compute_human_demonstration_episode_content_hash(record: Mapping[str, Any]) -> str:
    return sha256_payload(_semantic_episode_payload(record))


def build_human_demonstration_episode(
    *,
    episode_id: str,
    session_id: str,
    source_kind: str,
    started_at_ms: int,
    ended_at_ms: int,
    environment_ref: str,
    window_binding_ref: str,
    input_events: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
    scene_anchors: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
    correlation_refs: list[str] | tuple[str, ...] = (),
    artifact_hashes: list[str] | tuple[str, ...] = (),
    recorded_at_ms: int | None = None,
) -> dict[str, Any]:
    if isinstance(started_at_ms, bool) or not isinstance(started_at_ms, int) or started_at_ms <= 0:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STARTED_AT_INVALID")
    if isinstance(ended_at_ms, bool) or not isinstance(ended_at_ms, int) or ended_at_ms < started_at_ms:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_ENDED_AT_INVALID")
    record = {
        "schema": HUMAN_DEMONSTRATION_EPISODE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_EPISODE_CONTRACT,
        "episode_id": episode_id,
        "session_id": session_id,
        "source_kind": source_kind,
        "started_at_ms": started_at_ms,
        "ended_at_ms": ended_at_ms,
        "duration_ms": ended_at_ms - started_at_ms,
        "environment_ref": environment_ref,
        "window_binding_ref": window_binding_ref,
        "correlation_refs": list(correlation_refs),
        "artifact_hashes": list(artifact_hashes),
        "input_events": [dict(item) for item in input_events],
        "scene_anchors": [dict(item) for item in scene_anchors],
        "recorded_at_ms": int(recorded_at_ms if recorded_at_ms is not None else time.time() * 1000),
    }
    # Normalize once before computing the semantic hash.
    normalized = validate_human_demonstration_episode({**record, "content_hash": "sha256:" + "0" * 64}, verify_hash=False)
    normalized["content_hash"] = compute_human_demonstration_episode_content_hash(normalized)
    return validate_human_demonstration_episode(normalized)


def validate_human_demonstration_episode(payload: Any, *, verify_hash: bool = True) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "episode_id", "session_id", "source_kind", "content_hash",
        "started_at_ms", "ended_at_ms", "duration_ms", "recorded_at_ms",
        "environment_ref", "window_binding_ref", "correlation_refs", "artifact_hashes",
        "input_events", "scene_anchors",
    }
    if set(data) - allowed:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != HUMAN_DEMONSTRATION_EPISODE_SCHEMA:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != HUMAN_DEMONSTRATION_EPISODE_CONTRACT:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_CONTRACT_UNSUPPORTED")

    data["episode_id"] = validate_identifier(data.get("episode_id"), code="HUMAN_DEMONSTRATION_EPISODE_ID_INVALID")
    data["session_id"] = validate_identifier(data.get("session_id"), code="HUMAN_DEMONSTRATION_SESSION_ID_INVALID")
    source_kind = stable_text(data.get("source_kind"))
    if source_kind not in HUMAN_DEMONSTRATION_SOURCE_KINDS:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SOURCE_KIND_UNSUPPORTED")
    data["source_kind"] = source_kind
    data["environment_ref"] = _bounded_text(data.get("environment_ref"), code="HUMAN_DEMONSTRATION_ENVIRONMENT_REF_INVALID")
    data["window_binding_ref"] = _bounded_text(data.get("window_binding_ref"), code="HUMAN_DEMONSTRATION_WINDOW_BINDING_REF_INVALID")

    for key in ("started_at_ms", "ended_at_ms", "duration_ms", "recorded_at_ms"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise HumanDemonstrationEvidenceError(f"HUMAN_DEMONSTRATION_{key.upper()}_INVALID")
    if data["started_at_ms"] <= 0 or data["ended_at_ms"] < data["started_at_ms"]:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_TIME_RANGE_INVALID")
    if data["duration_ms"] != data["ended_at_ms"] - data["started_at_ms"]:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_DURATION_MISMATCH")
    if data["duration_ms"] > DEFAULT_MAX_EPISODE_DURATION_MS:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_DURATION_LIMIT_EXCEEDED")

    data["correlation_refs"] = _normalize_string_list(
        data.get("correlation_refs", []), code="HUMAN_DEMONSTRATION_CORRELATION_REFS_INVALID"
    )
    raw_hashes = data.get("artifact_hashes", [])
    if not isinstance(raw_hashes, (list, tuple)) or len(raw_hashes) > 256:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_ARTIFACT_HASHES_INVALID")
    data["artifact_hashes"] = list(dict.fromkeys(_valid_sha256(item) for item in raw_hashes))

    raw_events = data.get("input_events", [])
    if not isinstance(raw_events, list) or not raw_events or len(raw_events) > DEFAULT_MAX_INPUT_EVENTS:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_EVENTS_INVALID")
    events = [_normalize_input_event(item) for item in raw_events]
    if [item["sequence"] for item in events] != list(range(len(events))):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_SEQUENCE_NOT_CONTIGUOUS")
    if any(events[i]["offset_ms"] > events[i + 1]["offset_ms"] for i in range(len(events) - 1)):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_OFFSETS_NOT_MONOTONIC")
    if events[-1]["offset_ms"] > data["duration_ms"]:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_INPUT_OFFSET_OUT_OF_RANGE")
    data["input_events"] = events

    raw_anchors = data.get("scene_anchors", [])
    if not isinstance(raw_anchors, list) or len(raw_anchors) < 2 or len(raw_anchors) > DEFAULT_MAX_SCENE_ANCHORS:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_ANCHORS_INVALID")
    anchors = [_normalize_scene_anchor(item) for item in raw_anchors]
    if [item["sequence"] for item in anchors] != list(range(len(anchors))):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_SEQUENCE_NOT_CONTIGUOUS")
    if any(anchors[i]["offset_ms"] > anchors[i + 1]["offset_ms"] for i in range(len(anchors) - 1)):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_OFFSETS_NOT_MONOTONIC")
    if anchors[-1]["offset_ms"] > data["duration_ms"]:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_OFFSET_OUT_OF_RANGE")
    if anchors[0]["phase"] != "before" or anchors[-1]["phase"] != "after":
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_SCENE_BOUNDARY_ANCHORS_REQUIRED")
    data["scene_anchors"] = anchors

    content_hash = _valid_sha256(data.get("content_hash"))
    if verify_hash and content_hash != compute_human_demonstration_episode_content_hash(data):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_CONTENT_HASH_MISMATCH")
    data["content_hash"] = content_hash

    size_bytes = len(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    if size_bytes > DEFAULT_MAX_EPISODE_BYTES:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_SIZE_LIMIT_EXCEEDED")
    return deepcopy(data)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": HUMAN_DEMONSTRATION_STATE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_STATE_CONTRACT,
        "revision": 0,
        "records": [],
    }
    state["state_hash"] = state_hash(state)
    return state


def validate_human_demonstration_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    if set(data) - {"schema", "contract", "revision", "records", "state_hash"}:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != HUMAN_DEMONSTRATION_STATE_SCHEMA:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != HUMAN_DEMONSTRATION_STATE_CONTRACT:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_REVISION_INVALID")
    if not isinstance(data.get("records"), list):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_RECORDS_INVALID")
    records = [validate_human_demonstration_episode(item) for item in data["records"]]
    episode_ids = [item["episode_id"] for item in records]
    content_hashes = [item["content_hash"] for item in records]
    if len(episode_ids) != len(set(episode_ids)):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_DUPLICATE_EPISODE_ID")
    if len(content_hashes) != len(set(content_hashes)):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_DUPLICATE_CONTENT_HASH")
    data["records"] = records
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_STATE_HASH_MISMATCH")
    return deepcopy(data)


@dataclass(frozen=True, slots=True)
class HumanDemonstrationEpisodeSnapshot:
    repository_revision: int
    records: tuple[Mapping[str, Any], ...]
    state_hash: str


class HumanDemonstrationEpisodeEvidenceStore:
    """Append-only durable evidence store. No recording hooks or learning authority."""

    def __init__(self, root: str | Path | None = None, *, max_records: int = DEFAULT_MAX_RECORDS) -> None:
        if isinstance(max_records, bool) or not isinstance(max_records, int) or max_records <= 0:
            raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_MAX_RECORDS_INVALID")
        self.location = (
            HumanDemonstrationRepositoryLocation(str(Path(root).expanduser().resolve(strict=False)), "explicit_constructor", True, False)
            if root is not None
            else resolve_human_demonstration_repository_location()
        )
        self.root = Path(self.location.root)
        self.max_records = max_records
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="human_demonstration_episode_evidence",
            filename=HUMAN_DEMONSTRATION_FILENAME,
            state_schema=HUMAN_DEMONSTRATION_STATE_SCHEMA,
            state_contract=HUMAN_DEMONSTRATION_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_human_demonstration_state,
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": "human_demonstration_episode_evidence_store_diagnostics_v0_1",
            "contract": HUMAN_DEMONSTRATION_EPISODE_CONTRACT,
            "location": self.location.to_dict(),
            "repository": self.repository.diagnostics(),
            "append_only": True,
            "raw_input_is_capability_truth": False,
            "segmentation_authority": False,
            "capability_induction_authority": False,
            "learned_capability_registry_authority": False,
            "blueprint_materialization_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_observation_authority": False,
            "input_dispatch_authority": False,
            "capture_authority": False,
        }

    def snapshot(self) -> HumanDemonstrationEpisodeSnapshot:
        state = self.repository.load()
        return HumanDemonstrationEpisodeSnapshot(
            repository_revision=int(state["revision"]),
            records=tuple(deep_freeze(item) for item in state["records"]),
            state_hash=stable_text(state["state_hash"]),
        )

    def append(self, episode: Mapping[str, Any], *, expected_repository_revision: int) -> dict[str, Any]:
        normalized = validate_human_demonstration_episode(episode)
        state = self.repository.load()
        observed_revision = int(state["revision"])
        if observed_revision != int(expected_repository_revision):
            raise HumanDemonstrationEvidenceError(
                f"HUMAN_DEMONSTRATION_REPOSITORY_REVISION_CONFLICT:expected={expected_repository_revision}:observed={observed_revision}"
            )
        if len(state["records"]) >= self.max_records:
            raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_REPOSITORY_FULL")
        if any(item["episode_id"] == normalized["episode_id"] for item in state["records"]):
            raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_EPISODE_ID_ALREADY_EXISTS")
        if any(item["content_hash"] == normalized["content_hash"] for item in state["records"]):
            raise HumanDemonstrationEvidenceError("HUMAN_DEMONSTRATION_CONTENT_ALREADY_EXISTS")

        next_state = deepcopy(state)
        next_state["revision"] = observed_revision + 1
        next_state["records"].append(normalized)
        next_state["state_hash"] = state_hash(next_state)
        committed = self.repository.compare_and_swap_write(next_state, expected_revision=observed_revision)
        return {
            "schema": "human_demonstration_episode_append_result_v0_1",
            "ok": True,
            "committed": True,
            "episode_id": normalized["episode_id"],
            "content_hash": normalized["content_hash"],
            "repository_revision": int(committed["revision"]),
            "episode_is_capability": False,
            "segmentation_performed": False,
            "capability_induction_performed": False,
            "promotion_performed": False,
            "runtime_execution_performed": False,
            "input_dispatched": False,
        }


__all__ = [
    "DEFAULT_MAX_EPISODE_BYTES",
    "DEFAULT_MAX_EPISODE_DURATION_MS",
    "DEFAULT_MAX_INPUT_EVENTS",
    "DEFAULT_MAX_RECORDS",
    "DEFAULT_MAX_SCENE_ANCHORS",
    "HUMAN_DEMONSTRATION_EPISODE_CONTRACT",
    "HUMAN_DEMONSTRATION_EPISODE_SCHEMA",
    "HUMAN_DEMONSTRATION_FILENAME",
    "HUMAN_DEMONSTRATION_LOCATION_CONTRACT",
    "HUMAN_DEMONSTRATION_LOCATION_SCHEMA",
    "HUMAN_DEMONSTRATION_ROOT_ENV",
    "HUMAN_DEMONSTRATION_SOURCE_KINDS",
    "HUMAN_DEMONSTRATION_STATE_CONTRACT",
    "HUMAN_DEMONSTRATION_STATE_SCHEMA",
    "HumanDemonstrationEpisodeEvidenceStore",
    "HumanDemonstrationEpisodeSnapshot",
    "HumanDemonstrationEvidenceError",
    "HumanDemonstrationRepositoryLocation",
    "build_human_demonstration_episode",
    "compute_human_demonstration_episode_content_hash",
    "default_human_demonstration_root",
    "make_scene_anchor",
    "resolve_human_demonstration_repository_location",
    "validate_human_demonstration_episode",
    "validate_human_demonstration_state",
]
