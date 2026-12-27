from __future__ import annotations

"""Immutable content-addressed object storage for learned-knowledge assets.

LC3 provides a generic local byte store keyed only by SHA-256 content identity.
It is deliberately *not* a capability registry, package admission service, runtime
loader, or execution path.  Callers keep their own authority metadata and merely
reference immutable objects by hash.

Layout::

    <root>/objects/sha256/ab/abcdef...64hex

The store never crawls directories to discover meaning.  It only materializes or
resolves an exact content hash supplied by an authority-owning caller.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import BinaryIO, Iterator


LEARNED_KNOWLEDGE_OBJECT_STORE_SCHEMA = "learned_knowledge_object_store_v0_1"
LEARNED_KNOWLEDGE_OBJECT_STORE_CONTRACT = (
    "immutable_sha256_content_addressed_deduplicated_atomic_exact_hash_store_"
    "relocatable_no_semantic_authority_no_runtime_no_input_v0_1"
)
LEARNED_KNOWLEDGE_OBJECT_DIRNAME = "objects"
LEARNED_KNOWLEDGE_OBJECT_ALGORITHM = "sha256"
_HASH_RE = re.compile(r"^sha256:([0-9a-f]{64})$")


class LearnedKnowledgeObjectStoreError(ValueError):
    pass


def _validated_hash(value: str) -> str:
    text = str(value or "").strip().lower()
    if _HASH_RE.fullmatch(text) is None:
        raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_HASH_INVALID")
    return text


def _hash_bytes(value: bytes) -> str:
    return "sha256:" + sha256(value).hexdigest()


def _hash_file(path: Path, *, chunk_size: int = 1024 * 1024) -> tuple[str, int]:
    digest = sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            digest.update(block)
            size += len(block)
    return "sha256:" + digest.hexdigest(), size


@dataclass(frozen=True, slots=True)
class LearnedKnowledgeObjectRef:
    content_hash: str
    byte_size: int
    object_kind: str = "blob"
    schema: str = LEARNED_KNOWLEDGE_OBJECT_STORE_SCHEMA

    def __post_init__(self) -> None:
        _validated_hash(self.content_hash)
        if isinstance(self.byte_size, bool) or not isinstance(self.byte_size, int) or self.byte_size < 0:
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_SIZE_INVALID")
        if not str(self.object_kind or "").strip():
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_KIND_EMPTY")
        if self.schema != LEARNED_KNOWLEDGE_OBJECT_STORE_SCHEMA:
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_REF_SCHEMA_UNSUPPORTED")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "content_hash": self.content_hash,
            "byte_size": int(self.byte_size),
            "object_kind": self.object_kind,
        }


@dataclass(frozen=True, slots=True)
class LearnedKnowledgeObjectPutResult:
    ok: bool
    created: bool
    deduplicated: bool
    ref: LearnedKnowledgeObjectRef
    object_path: str
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": LEARNED_KNOWLEDGE_OBJECT_STORE_SCHEMA,
            "contract": LEARNED_KNOWLEDGE_OBJECT_STORE_CONTRACT,
            "operation": "put",
            "ok": bool(self.ok),
            "created": bool(self.created),
            "deduplicated": bool(self.deduplicated),
            "ref": self.ref.to_dict(),
            "object_path": self.object_path,
            "error_code": self.error_code,
            "detail": self.detail,
            "content_addressed": True,
            "runtime_authority": False,
            "input_authority": False,
            "registry_authority": False,
            "package_admission_authority": False,
        }


class LearnedKnowledgeObjectStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.objects_root = self.root / LEARNED_KNOWLEDGE_OBJECT_DIRNAME
        self._lock_path = self.objects_root / ".object_store.lock"
        self._lock = threading.RLock()

    def object_path(self, content_hash: str) -> Path:
        normalized = _validated_hash(content_hash)
        digest = normalized.split(":", 1)[1]
        return self.objects_root / LEARNED_KNOWLEDGE_OBJECT_ALGORITHM / digest[:2] / digest

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.objects_root.mkdir(parents=True, exist_ok=True)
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

    def _verify_existing(self, path: Path, expected_hash: str, expected_size: int | None = None) -> int:
        if not path.is_file():
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_MISSING")
        actual_hash, actual_size = _hash_file(path)
        if actual_hash != expected_hash:
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_EXISTING_HASH_MISMATCH")
        if expected_size is not None and actual_size != expected_size:
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_EXISTING_SIZE_MISMATCH")
        return actual_size

    def put_bytes(
        self,
        payload: bytes,
        *,
        expected_hash: str = "",
        object_kind: str = "blob",
    ) -> LearnedKnowledgeObjectPutResult:
        if not isinstance(payload, bytes):
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_BYTES_REQUIRED")
        actual_hash = _hash_bytes(payload)
        if expected_hash and actual_hash != _validated_hash(expected_hash):
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_SOURCE_HASH_MISMATCH")
        return self._put_payload(payload, content_hash=actual_hash, object_kind=object_kind)

    def _put_payload(self, payload: bytes, *, content_hash: str, object_kind: str) -> LearnedKnowledgeObjectPutResult:
        normalized = _validated_hash(content_hash)
        destination = self.object_path(normalized)
        ref = LearnedKnowledgeObjectRef(normalized, len(payload), str(object_kind or "blob").strip())
        with self._lock:
            with self._exclusive_file_lock():
                if destination.exists():
                    self._verify_existing(destination, normalized, len(payload))
                    return LearnedKnowledgeObjectPutResult(True, False, True, ref, str(destination.resolve(strict=False)))
                destination.parent.mkdir(parents=True, exist_ok=True)
                temp_path: Path | None = None
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        prefix=f".{destination.name}.",
                        suffix=".tmp",
                        dir=destination.parent,
                        delete=False,
                    ) as handle:
                        temp_path = Path(handle.name)
                        handle.write(payload)
                        handle.flush()
                        os.fsync(handle.fileno())
                    # Verify staged bytes before publishing the immutable object.
                    staged_hash, staged_size = _hash_file(temp_path)
                    if staged_hash != normalized or staged_size != len(payload):
                        raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_STAGED_HASH_MISMATCH")
                    os.replace(temp_path, destination)
                    temp_path = None
                finally:
                    if temp_path is not None:
                        try:
                            temp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                self._verify_existing(destination, normalized, len(payload))
                return LearnedKnowledgeObjectPutResult(True, True, False, ref, str(destination.resolve(strict=False)))

    def put_file(
        self,
        source_path: str | Path,
        *,
        expected_hash: str = "",
        object_kind: str = "blob",
    ) -> LearnedKnowledgeObjectPutResult:
        source = Path(source_path).expanduser().resolve(strict=False)
        if not source.is_file():
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_SOURCE_MISSING")
        actual_hash, size = _hash_file(source)
        if expected_hash and actual_hash != _validated_hash(expected_hash):
            raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_SOURCE_HASH_MISMATCH")
        destination = self.object_path(actual_hash)
        ref = LearnedKnowledgeObjectRef(actual_hash, size, str(object_kind or "blob").strip())
        with self._lock:
            with self._exclusive_file_lock():
                if destination.exists():
                    self._verify_existing(destination, actual_hash, size)
                    return LearnedKnowledgeObjectPutResult(True, False, True, ref, str(destination.resolve(strict=False)))
                destination.parent.mkdir(parents=True, exist_ok=True)
                temp_path: Path | None = None
                try:
                    with source.open("rb") as src, tempfile.NamedTemporaryFile(
                        mode="wb",
                        prefix=f".{destination.name}.",
                        suffix=".tmp",
                        dir=destination.parent,
                        delete=False,
                    ) as dst:
                        temp_path = Path(dst.name)
                        while True:
                            block = src.read(1024 * 1024)
                            if not block:
                                break
                            dst.write(block)
                        dst.flush()
                        os.fsync(dst.fileno())
                    staged_hash, staged_size = _hash_file(temp_path)
                    if staged_hash != actual_hash or staged_size != size:
                        raise LearnedKnowledgeObjectStoreError("LEARNED_KNOWLEDGE_OBJECT_STAGED_HASH_MISMATCH")
                    os.replace(temp_path, destination)
                    temp_path = None
                finally:
                    if temp_path is not None:
                        try:
                            temp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                self._verify_existing(destination, actual_hash, size)
                return LearnedKnowledgeObjectPutResult(True, True, False, ref, str(destination.resolve(strict=False)))

    def resolve(self, content_hash: str, *, verify: bool = True) -> Path | None:
        normalized = _validated_hash(content_hash)
        path = self.object_path(normalized)
        if not path.is_file():
            return None
        if verify:
            try:
                self._verify_existing(path, normalized)
            except LearnedKnowledgeObjectStoreError:
                return None
        return path.resolve(strict=False)

    def contains(self, content_hash: str, *, verify: bool = True) -> bool:
        return self.resolve(content_hash, verify=verify) is not None

    def snapshot(self) -> dict[str, object]:
        return {
            "schema": LEARNED_KNOWLEDGE_OBJECT_STORE_SCHEMA,
            "contract": LEARNED_KNOWLEDGE_OBJECT_STORE_CONTRACT,
            "root": str(self.root),
            "objects_root": str(self.objects_root),
            "algorithm": LEARNED_KNOWLEDGE_OBJECT_ALGORITHM,
            "layout": "objects/sha256/<prefix>/<digest>",
            "content_addressed": True,
            "deduplicated": True,
            "immutable_objects": True,
            "directory_discovery": False,
            "runtime_authority": False,
            "input_authority": False,
            "registry_authority": False,
            "package_admission_authority": False,
        }


__all__ = [
    "LEARNED_KNOWLEDGE_OBJECT_STORE_SCHEMA",
    "LEARNED_KNOWLEDGE_OBJECT_STORE_CONTRACT",
    "LEARNED_KNOWLEDGE_OBJECT_DIRNAME",
    "LearnedKnowledgeObjectStoreError",
    "LearnedKnowledgeObjectRef",
    "LearnedKnowledgeObjectPutResult",
    "LearnedKnowledgeObjectStore",
]
