from __future__ import annotations

"""Exact Saved Blueprint executable identity used across verification/admission seams.

This module owns no execution or mutation authority.  It captures two complementary
facts for one normal Saved Blueprint v2 file:

- exact bytes (what file was actually pinned), and
- canonical product blueprint identity (what the standard compiler projects as the
  executable Blueprint protocol identity, excluding project/module authoring metadata).

Downstream reviewed consumers may compare the current file with a previously pinned
identity, but they must never replace the pinned fact with a freshly computed one.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.product_run_viewmodel import PRODUCT_RUN_IDENTITY_SCHEMA
from automation_studio.project_module_authoring import strip_project_module_authoring_metadata


SAVED_BLUEPRINT_EXECUTABLE_IDENTITY_SCHEMA = "saved_blueprint_executable_identity_v0_1"


class SavedBlueprintExecutableIdentityError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "SBEI_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _resolved(path_value: str | Path) -> Path:
    return Path(path_value).expanduser().resolve(strict=False)


def _exact_file_sha256(path: Path) -> str:
    if not path.is_file():
        raise SavedBlueprintExecutableIdentityError("SBEI_BLUEPRINT_MISSING")
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _canonical_product_blueprint_identity(path: Path) -> str:
    try:
        project = load_blueprint_v2(path)
    except Exception as exc:
        raise SavedBlueprintExecutableIdentityError(
            "SBEI_BLUEPRINT_INVALID", type(exc).__name__
        ) from exc
    payload = strip_project_module_authoring_metadata(project.to_dict())
    return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _validate_sha256_prefixed(value: Any, *, code: str) -> str:
    text = str(value or "").strip().lower()
    if not text.startswith("sha256:") or len(text) != 71:
        raise SavedBlueprintExecutableIdentityError(code)
    digest = text[7:]
    if any(ch not in "0123456789abcdef" for ch in digest):
        raise SavedBlueprintExecutableIdentityError(code)
    return text


def _validate_raw_sha256(value: Any, *, code: str) -> str:
    text = str(value or "").strip().lower()
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise SavedBlueprintExecutableIdentityError(code)
    return text


def validate_saved_blueprint_executable_identity(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise SavedBlueprintExecutableIdentityError("SBEI_IDENTITY_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    required = {
        "schema",
        "blueprint_path",
        "blueprint_sha256",
        "blueprint_identity_schema",
        "blueprint_identity",
    }
    if set(item) != required:
        raise SavedBlueprintExecutableIdentityError("SBEI_IDENTITY_FIELDS_INVALID")
    if item.get("schema") != SAVED_BLUEPRINT_EXECUTABLE_IDENTITY_SCHEMA:
        raise SavedBlueprintExecutableIdentityError("SBEI_IDENTITY_SCHEMA_UNSUPPORTED")
    path = str(item.get("blueprint_path") or "").strip()
    if not path or any(ord(ch) < 32 for ch in path):
        raise SavedBlueprintExecutableIdentityError("SBEI_BLUEPRINT_PATH_INVALID")
    item["blueprint_path"] = str(_resolved(path))
    item["blueprint_sha256"] = _validate_sha256_prefixed(
        item.get("blueprint_sha256"), code="SBEI_BLUEPRINT_SHA256_INVALID"
    )
    if str(item.get("blueprint_identity_schema") or "") != PRODUCT_RUN_IDENTITY_SCHEMA:
        raise SavedBlueprintExecutableIdentityError("SBEI_PRODUCT_IDENTITY_SCHEMA_INVALID")
    item["blueprint_identity_schema"] = PRODUCT_RUN_IDENTITY_SCHEMA
    item["blueprint_identity"] = _validate_raw_sha256(
        item.get("blueprint_identity"), code="SBEI_PRODUCT_IDENTITY_INVALID"
    )
    return item


def capture_saved_blueprint_executable_identity(path_value: str | Path) -> dict[str, Any]:
    path = _resolved(path_value)
    return validate_saved_blueprint_executable_identity(
        {
            "schema": SAVED_BLUEPRINT_EXECUTABLE_IDENTITY_SCHEMA,
            "blueprint_path": str(path),
            "blueprint_sha256": _exact_file_sha256(path),
            "blueprint_identity_schema": PRODUCT_RUN_IDENTITY_SCHEMA,
            "blueprint_identity": _canonical_product_blueprint_identity(path),
        }
    )


def verify_current_saved_blueprint_executable_identity(
    path_value: str | Path,
    expected: Mapping[str, Any],
) -> dict[str, Any]:
    expected_item = validate_saved_blueprint_executable_identity(expected)
    current = capture_saved_blueprint_executable_identity(path_value)
    if current["blueprint_path"] != expected_item["blueprint_path"]:
        raise SavedBlueprintExecutableIdentityError("SBEI_BLUEPRINT_PATH_MISMATCH")
    if current["blueprint_sha256"] != expected_item["blueprint_sha256"]:
        raise SavedBlueprintExecutableIdentityError("SBEI_BLUEPRINT_BYTES_DRIFT")
    if current["blueprint_identity_schema"] != expected_item["blueprint_identity_schema"]:
        raise SavedBlueprintExecutableIdentityError("SBEI_PRODUCT_IDENTITY_SCHEMA_DRIFT")
    if current["blueprint_identity"] != expected_item["blueprint_identity"]:
        raise SavedBlueprintExecutableIdentityError("SBEI_PRODUCT_IDENTITY_DRIFT")
    return current


__all__ = [
    "SAVED_BLUEPRINT_EXECUTABLE_IDENTITY_SCHEMA",
    "SavedBlueprintExecutableIdentityError",
    "capture_saved_blueprint_executable_identity",
    "validate_saved_blueprint_executable_identity",
    "verify_current_saved_blueprint_executable_identity",
]
