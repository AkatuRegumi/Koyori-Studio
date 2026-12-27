from __future__ import annotations

"""V4.496 Body Vocabulary catalog and reusable primitive binding.

This module creates a durable *body vocabulary* over already-saved deterministic
body-action Blueprints. It is a separate product domain from LearnedCapability:
entries say how the body can actuate, not when/why a gameplay action should be
chosen.

The repository stores only stable opaque refs plus pinned Saved Blueprint
identity and optional ProductWindowTarget profile scope. Resolution always
revalidates the pinned file before returning a reusable primitive binding.
No RuntimePlan, Runner, input, capture, planner, teaching, or LearnedCapability
authority is owned here.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Iterator, Mapping
from uuid import uuid4

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_authoring_contract import validate_blueprint_authoring_document
from automation_studio.nodes import NodeRegistry


BODY_VOCABULARY_REPOSITORY_SCHEMA = "body_vocabulary_repository_v0_1"


def observed_key_press(project):
    """Only a single window observation feeding one supervised press."""
    nodes = [n for n in project.nodes if n.enabled and not n.spec.startswith("resource.")]
    if len(nodes) != 2 or project.subblueprint_instances or project.watchers:
        return None
    entry = project.node_map().get(project.entry_node)
    key = next((n for n in nodes if n.spec == "input.key_press"), None)
    if not entry or entry.spec != "orchestrator.scene_state_source" or not key:
        return None
    if [(e.src_node, e.src_port, e.dst_node, e.dst_port) for e in project.edges
            if e.enabled and e.kind != "resource"] != [(entry.id, "success", key.id, "exec_in")]:
        return None
    if not any(e.enabled and e.dst_node == key.id and e.dst_port == "supervised_desktop_io_policy"
               for e in project.edges):
        return None
    if not any(r.id == entry.params.get("capture_source_id") and r.resource_type == "capture_source"
               and r.value.get("source_kind") == "window_client" and r.value.get("target_role") == "primary"
               for r in project.resources):
        return None
    return key


BODY_VOCABULARY_REPOSITORY_CONTRACT = (
    "durable_body_primitive_catalog_pinned_saved_blueprint_identity_optional_productwindowtarget_scope_"
    "atomic_revisioned_state_no_learnedcapability_registry_planner_runtimeplan_runner_capture_or_input_authority_v0_1"
)
BODY_VOCABULARY_STATE_SCHEMA = "body_vocabulary_state_v0_1"
BODY_VOCABULARY_STATE_CONTRACT = (
    "opaque_body_action_ref_to_normal_saved_blueprint_binding_with_exact_hash_and_optional_target_scope_v0_1"
)
BODY_VOCABULARY_ENTRY_SCHEMA = "body_vocabulary_entry_v0_1"
BODY_VOCABULARY_BINDING_SCHEMA = "body_vocabulary_binding_v0_1"
BODY_ACTION_PURPOSE = "deterministic_body_action_authoring"


class BodyVocabularyError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: Mapping[str, Any]) -> str:
    material = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + sha256(_canonical_json(material).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _safe_relative_to(path: Path, root: Path) -> str:
    try:
        return path.resolve(strict=False).relative_to(root.resolve(strict=False)).as_posix()
    except ValueError as exc:
        raise BodyVocabularyError("BODY_VOCABULARY_BLUEPRINT_OUTSIDE_PROJECT_ROOT") from exc


@dataclass(frozen=True, slots=True)
class BodyVocabularyEntry:
    body_action_ref: str
    display_name: str
    action_kind: str
    physical_control: str
    duration_s: float
    target_profile_id: str
    blueprint_relative_path: str
    blueprint_sha256: str
    created_at_ms: int
    schema: str = BODY_VOCABULARY_ENTRY_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "body_action_ref": self.body_action_ref,
            "display_name": self.display_name,
            "action_kind": self.action_kind,
            "physical_control": self.physical_control,
            "duration_s": float(self.duration_s),
            "target_profile_id": self.target_profile_id,
            "blueprint_relative_path": self.blueprint_relative_path,
            "blueprint_sha256": self.blueprint_sha256,
            "created_at_ms": int(self.created_at_ms),
            "learned_capability": False,
            "semantic_effect_claimed": False,
            "execution_authority": False,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "BodyVocabularyEntry":
        data = dict(raw or {})
        ref = _text(data.get("body_action_ref"))
        if not ref.startswith("body_action."):
            raise BodyVocabularyError("BODY_VOCABULARY_REF_INVALID")
        locator = _text(data.get("blueprint_relative_path"))
        p = Path(locator)
        if not locator or p.is_absolute() or ".." in p.parts:
            raise BodyVocabularyError("BODY_VOCABULARY_LOCATOR_INVALID")
        digest = _text(data.get("blueprint_sha256"))
        if not digest.startswith("sha256:") or len(digest) != 71:
            raise BodyVocabularyError("BODY_VOCABULARY_SHA256_INVALID")
        action_kind = _text(data.get("action_kind"))
        if action_kind != "key_press":
            raise BodyVocabularyError("BODY_VOCABULARY_ACTION_KIND_UNSUPPORTED")
        control = _text(data.get("physical_control"))
        if not control:
            raise BodyVocabularyError("BODY_VOCABULARY_PHYSICAL_CONTROL_REQUIRED")
        return cls(
            body_action_ref=ref,
            display_name=_text(data.get("display_name")) or ref,
            action_kind=action_kind,
            physical_control=control,
            duration_s=float(data.get("duration_s", 0.0) or 0.0),
            target_profile_id=_text(data.get("target_profile_id")),
            blueprint_relative_path=locator,
            blueprint_sha256=digest,
            created_at_ms=int(data.get("created_at_ms", 0) or 0),
        )


class BodyVocabularyRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve(strict=False)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        state = {
            "schema": BODY_VOCABULARY_STATE_SCHEMA,
            "contract": BODY_VOCABULARY_STATE_CONTRACT,
            "revision": 0,
            "entries": [],
            "state_hash": "",
        }
        state["state_hash"] = _state_hash(state)
        return state

    @staticmethod
    def _validate_state(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise BodyVocabularyError("BODY_VOCABULARY_STATE_OBJECT_REQUIRED")
        state = deepcopy(dict(raw))
        if _text(state.get("schema")) != BODY_VOCABULARY_STATE_SCHEMA:
            raise BodyVocabularyError("BODY_VOCABULARY_STATE_SCHEMA_INVALID")
        if _text(state.get("contract")) != BODY_VOCABULARY_STATE_CONTRACT:
            raise BodyVocabularyError("BODY_VOCABULARY_STATE_CONTRACT_INVALID")
        revision = state.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise BodyVocabularyError("BODY_VOCABULARY_STATE_REVISION_INVALID")
        entries = state.get("entries")
        if not isinstance(entries, list) or any(not isinstance(item, Mapping) for item in entries):
            raise BodyVocabularyError("BODY_VOCABULARY_STATE_ENTRIES_INVALID")
        parsed = [BodyVocabularyEntry.from_dict(item) for item in entries]
        refs = [item.body_action_ref for item in parsed]
        if len(refs) != len(set(refs)):
            raise BodyVocabularyError("BODY_VOCABULARY_DUPLICATE_REF")
        if _text(state.get("state_hash")) != _state_hash(state):
            raise BodyVocabularyError("BODY_VOCABULARY_STATE_HASH_MISMATCH")
        return state

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_state()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise BodyVocabularyError(
                f"BODY_VOCABULARY_STATE_READ_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        return self._validate_state(raw)

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            if not self.path.exists():
                return self._empty_state()
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _atomic_write_unlocked(self, state: Mapping[str, Any]) -> None:
        target = deepcopy(dict(state))
        target["state_hash"] = ""
        target["state_hash"] = _state_hash(target)
        target = self._validate_state(target)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        text = json.dumps(target, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.path.parent,
                delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def append_if_absent(self, entry: BodyVocabularyEntry) -> tuple[BodyVocabularyEntry, bool, int]:
        with self._thread_lock:
            with self._exclusive_file_lock():
                state = self._load_unlocked()
                parsed = [BodyVocabularyEntry.from_dict(item) for item in state["entries"]]
                for existing in parsed:
                    if (
                        existing.blueprint_relative_path == entry.blueprint_relative_path
                        and existing.blueprint_sha256 == entry.blueprint_sha256
                        and existing.target_profile_id == entry.target_profile_id
                    ):
                        return existing, False, int(state["revision"])
                next_state = {
                    "schema": BODY_VOCABULARY_STATE_SCHEMA,
                    "contract": BODY_VOCABULARY_STATE_CONTRACT,
                    "revision": int(state["revision"]) + 1,
                    "entries": [item.to_dict() for item in parsed] + [entry.to_dict()],
                    "state_hash": "",
                }
                self._atomic_write_unlocked(next_state)
                return entry, True, int(next_state["revision"])

    def remove_by_ref(
        self,
        body_action_ref: str,
    ) -> tuple[BodyVocabularyEntry | None, bool, int]:
        wanted = _text(body_action_ref)
        if not wanted:
            raise BodyVocabularyError("BODY_VOCABULARY_REF_REQUIRED")
        with self._thread_lock:
            with self._exclusive_file_lock():
                state = self._load_unlocked()
                parsed = [BodyVocabularyEntry.from_dict(item) for item in state["entries"]]
                removed: BodyVocabularyEntry | None = None
                kept: list[BodyVocabularyEntry] = []
                for item in parsed:
                    if item.body_action_ref == wanted and removed is None:
                        removed = item
                        continue
                    kept.append(item)
                if removed is None:
                    return None, False, int(state["revision"])
                next_state = {
                    "schema": BODY_VOCABULARY_STATE_SCHEMA,
                    "contract": BODY_VOCABULARY_STATE_CONTRACT,
                    "revision": int(state["revision"]) + 1,
                    "entries": [item.to_dict() for item in kept],
                    "state_hash": "",
                }
                self._atomic_write_unlocked(next_state)
                return removed, True, int(next_state["revision"])


class BodyVocabularyService:
    def __init__(
        self,
        *,
        project_root: str | Path,
        state_root: str | Path,
        node_registry: NodeRegistry,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.node_registry = node_registry
        self.repository = BodyVocabularyRepository(
            Path(state_root).expanduser().resolve(strict=False) / "body_vocabulary.json"
        )
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))

    def _inspect_body_blueprint(self, path: Path) -> dict[str, Any]:
        resolved = path.expanduser().resolve(strict=False)
        if not resolved.is_file():
            raise BodyVocabularyError("BODY_VOCABULARY_BLUEPRINT_MISSING")
        relative = _safe_relative_to(resolved, self.project_root)
        project = load_blueprint_v2(resolved)
        validation = validate_blueprint_authoring_document(
            project,
            self.node_registry,
            source_path=resolved,
        )
        if not validation.ok:
            raise BodyVocabularyError(
                "BODY_VOCABULARY_BLUEPRINT_STANDARD_VALIDATION_FAILED:"
                + "; ".join(str(item) for item in validation.errors[:20])
            )
        meta = dict(project.meta or {})
        if _text(meta.get("purpose")) != BODY_ACTION_PURPOSE or meta.get("human_authored_body_fact") is not True:
            raise BodyVocabularyError("BODY_VOCABULARY_NOT_DETERMINISTIC_BODY_ACTION")
        enabled = [node for node in project.nodes if bool(node.enabled)]
        node = (enabled[0] if len(enabled) == 1 and enabled[0].spec == "input.key_press"
                and project.entry_node == enabled[0].id else observed_key_press(project))
        if node is None:
            raise BodyVocabularyError("BODY_VOCABULARY_BODY_ACTION_SHAPE_UNSUPPORTED")
        key = _text(node.params.get("key"))
        if not key:
            raise BodyVocabularyError("BODY_VOCABULARY_KEY_MISSING")
        return {
            "project": project,
            "path": resolved,
            "relative_path": relative,
            "sha256": _file_sha256(resolved),
            "display_name": _text(project.name) or key,
            "action_kind": "key_press",
            "physical_control": key,
            "duration_s": float(node.params.get("duration", 0.0) or 0.0),
        }

    def import_blueprint(
        self,
        *,
        blueprint_path: str | Path,
        target_profile_id: str = "",
        display_name: str = "",
    ) -> dict[str, Any]:
        inspected = self._inspect_body_blueprint(Path(blueprint_path))
        name = _text(display_name) or inspected["display_name"]
        entry = BodyVocabularyEntry(
            body_action_ref="body_action." + uuid4().hex,
            display_name=name,
            action_kind=inspected["action_kind"],
            physical_control=inspected["physical_control"],
            duration_s=inspected["duration_s"],
            target_profile_id=_text(target_profile_id),
            blueprint_relative_path=inspected["relative_path"],
            blueprint_sha256=inspected["sha256"],
            created_at_ms=int(self._now_ms()),
        )
        committed, created, revision = self.repository.append_if_absent(entry)
        return {
            "schema": BODY_VOCABULARY_REPOSITORY_SCHEMA,
            "contract": BODY_VOCABULARY_REPOSITORY_CONTRACT,
            "ok": True,
            "created": created,
            "revision": revision,
            "entry": committed.to_dict(),
            "learned_capability_created": False,
            "registry_mutated": False,
            "planner_authority": False,
            "execution_authority": False,
            "input_authority": False,
        }

    def remove(
        self,
        *,
        body_action_ref: str,
    ) -> dict[str, Any]:
        removed, changed, revision = self.repository.remove_by_ref(body_action_ref)
        if not changed or removed is None:
            raise BodyVocabularyError("BODY_VOCABULARY_REF_NOT_FOUND")
        blueprint_path = (
            self.project_root / removed.blueprint_relative_path
        ).resolve(strict=False)
        return {
            "schema": BODY_VOCABULARY_REPOSITORY_SCHEMA,
            "contract": BODY_VOCABULARY_REPOSITORY_CONTRACT,
            "ok": True,
            "removed": True,
            "revision": revision,
            "entry": removed.to_dict(),
            "blueprint_preserved": blueprint_path.exists(),
            "blueprint_path": blueprint_path.as_posix(),
            "learned_capability_removed": False,
            "registry_mutated": False,
            "planner_authority": False,
            "execution_authority": False,
            "input_authority": False,
        }

    def catalog(self, *, current_target_profile_id: str = "") -> dict[str, Any]:
        state = self.repository.load()
        current = _text(current_target_profile_id)
        entries: list[dict[str, Any]] = []
        for raw in state["entries"]:
            entry = BodyVocabularyEntry.from_dict(raw)
            item = entry.to_dict()
            scoped = bool(entry.target_profile_id)
            item["scope_status"] = (
                "GLOBAL"
                if not scoped
                else "CURRENT_TARGET"
                if current and entry.target_profile_id == current
                else "OTHER_TARGET"
                if current
                else "TARGET_CONTEXT_UNAVAILABLE"
            )
            item["usable_in_current_target"] = bool(
                not scoped or (current and entry.target_profile_id == current)
            )
            entries.append(item)
        return {
            "schema": BODY_VOCABULARY_REPOSITORY_SCHEMA,
            "contract": BODY_VOCABULARY_REPOSITORY_CONTRACT,
            "revision": int(state["revision"]),
            "entry_count": len(entries),
            "current_target_profile_id": current,
            "entries": entries,
            "learned_capability_registry": False,
            "planner_authority": False,
            "execution_authority": False,
            "input_authority": False,
        }

    def resolve(
        self,
        *,
        body_action_ref: str,
        current_target_profile_id: str = "",
    ) -> dict[str, Any]:
        wanted = _text(body_action_ref)
        if not wanted:
            raise BodyVocabularyError("BODY_VOCABULARY_REF_REQUIRED")
        state = self.repository.load()
        selected: BodyVocabularyEntry | None = None
        for raw in state["entries"]:
            entry = BodyVocabularyEntry.from_dict(raw)
            if entry.body_action_ref == wanted:
                selected = entry
                break
        if selected is None:
            raise BodyVocabularyError("BODY_VOCABULARY_REF_NOT_FOUND")
        current = _text(current_target_profile_id)
        if selected.target_profile_id and selected.target_profile_id != current:
            raise BodyVocabularyError("BODY_VOCABULARY_TARGET_SCOPE_MISMATCH")
        path = (self.project_root / selected.blueprint_relative_path).resolve(strict=False)
        inspected = self._inspect_body_blueprint(path)
        if inspected["sha256"] != selected.blueprint_sha256:
            raise BodyVocabularyError("BODY_VOCABULARY_BLUEPRINT_HASH_DRIFT")
        return {
            "schema": BODY_VOCABULARY_BINDING_SCHEMA,
            "contract": BODY_VOCABULARY_REPOSITORY_CONTRACT,
            "ok": True,
            "body_action_ref": selected.body_action_ref,
            "display_name": selected.display_name,
            "action_kind": selected.action_kind,
            "physical_control": selected.physical_control,
            "duration_s": float(selected.duration_s),
            "target_profile_id": selected.target_profile_id,
            "blueprint_path": path.as_posix(),
            "blueprint_sha256": selected.blueprint_sha256,
            "normal_saved_blueprint_v2": True,
            "learned_capability": False,
            "semantic_effect_claimed": False,
            "planner_authority": False,
            "execution_authority": False,
            "input_authority": False,
        }


__all__ = [
    "BODY_VOCABULARY_BINDING_SCHEMA",
    "BODY_VOCABULARY_ENTRY_SCHEMA",
    "BODY_VOCABULARY_REPOSITORY_CONTRACT",
    "BODY_VOCABULARY_REPOSITORY_SCHEMA",
    "BODY_VOCABULARY_STATE_CONTRACT",
    "BODY_VOCABULARY_STATE_SCHEMA",
    "BodyVocabularyEntry",
    "BodyVocabularyError",
    "BodyVocabularyRepository",
    "BodyVocabularyService",
]
