from __future__ import annotations

"""Project-owned Observation Layer Stack.

OL1 gives one stable Base Observation a durable, portable set of typed authoring
layers.  A layer key is stable within one exact Base Observation. Re-authoring
that key updates the same layer asset and advances its layer revision instead of
creating a new Observation Blueprint or a second observer with the same meaning.

PJF2 remains metadata/discovery authority only. This product seam owns the
Observation-layer payload bytes plus exact keyed revisioning; it owns no
Capture, model binding/approval/admission, RuntimePlan, Runner or Input.
"""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Sequence

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndex,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectAssetRelationship,
    KoyoriProjectStableIdentity,
    OWNERSHIP_INTERNAL,
    RELATION_GENERATED_FROM,
)
from automation_studio.koyori_project_asset_resolution import (
    KoyoriProjectAssetResolver,
    RESOLUTION_RESOLVED,
)
from automation_studio.koyori_project_manifest import load_koyori_project_manifest
from automation_studio.observation_layer_composition import (
    OBSERVATION_LAYER_CONTRACT,
    OBSERVATION_LAYER_SCHEMA,
    ObservationAuthoringLayer,
    inspect_observation_layer_base,
)


PROJECT_OBSERVATION_LAYER_STACK_SCHEMA = "project_observation_layer_stack_v0_1"
PROJECT_OBSERVATION_LAYER_STACK_CONTRACT = (
    "pjf2_indexed_stable_base_observation_typed_layer_stack_exact_keyed_upsert_"
    "revision_no_base_clone_no_model_authority_no_runtime_authority_v0_1"
)
OBSERVATION_LAYER_ASSET_KIND = "observation_layer"
OBSERVATION_LAYER_IDENTITY_TYPE = "observation_layer"
OBSERVATION_LAYER_AUTHORITY = "observation_layer_composition"
OBSERVATION_LAYER_RELATION_PURPOSE = "observation_layer_stack"
_PROJECT_LAYER_ROOT = Path("Assets") / "observation_layers"
_LAYER_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")
_REVISION_RE = re.compile(r"^rev-([0-9]{6})$")


class ProjectObservationLayerStackError(ValueError):
    pass


@dataclass(frozen=True)
class ProjectObservationLayerUpsertResult:
    schema: str
    contract: str
    project_id: str
    base_asset_id: str
    base_observation_path: str
    base_observation_sha256: str
    layer_key: str
    layer_asset_id: str
    layer_path: str
    layer_revision: int
    layer_revision_text: str
    created: bool
    index_revision: int
    base_blueprint_mutated: bool = False
    base_observation_cloned: bool = False
    model_authority_mutated: bool = False
    runtime_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "project_id": self.project_id,
            "base_asset_id": self.base_asset_id,
            "base_observation_path": self.base_observation_path,
            "base_observation_sha256": self.base_observation_sha256,
            "layer_key": self.layer_key,
            "layer_asset_id": self.layer_asset_id,
            "layer_path": self.layer_path,
            "layer_revision": int(self.layer_revision),
            "layer_revision_text": self.layer_revision_text,
            "created": bool(self.created),
            "index_revision": int(self.index_revision),
            "base_blueprint_mutated": False,
            "base_observation_cloned": False,
            "model_authority_mutated": False,
            "runtime_authority": False,
        }


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            dict(value),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _validate_layer_key(value: Any) -> str:
    key = str(value or "").strip().lower()
    if not _LAYER_KEY_RE.fullmatch(key):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_KEY_INVALID"
        )
    return key


def _revision_text(revision: int) -> str:
    if isinstance(revision, bool) or not isinstance(revision, int) or revision <= 0:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_REVISION_INVALID"
        )
    return f"rev-{revision:06d}"


def _parse_revision(value: Any) -> int:
    match = _REVISION_RE.fullmatch(str(value or "").strip())
    if match is None:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_REVISION_TEXT_INVALID"
        )
    return int(match.group(1))


def _layer_identity(base_sha: str, layer_key: str) -> KoyoriProjectStableIdentity:
    return KoyoriProjectStableIdentity(
        identity_type=OBSERVATION_LAYER_IDENTITY_TYPE,
        identity={
            "base_observation_sha256": "sha256:" + base_sha,
            "layer_key": layer_key,
        },
    )


def _identity_token(base_sha: str, layer_key: str) -> str:
    payload = (
        "observation_layer\0"
        + base_sha
        + "\0"
        + layer_key
    ).encode("utf-8")
    return sha256(payload).hexdigest()


def _layer_asset_id(base_sha: str, layer_key: str) -> str:
    return "asset.observation_layer." + _identity_token(base_sha, layer_key)[:24]


def _layer_relationship_id(base_sha: str, layer_key: str) -> str:
    return "rel.observation_layer." + _identity_token(base_sha, layer_key)[:24]


def _layer_relative_path(base_sha: str, layer_key: str) -> Path:
    token = _identity_token(base_sha, layer_key)
    safe = re.sub(r"[^a-z0-9._-]+", "_", layer_key).strip("._-") or "layer"
    safe = safe[:64]
    return (
        _PROJECT_LAYER_ROOT
        / base_sha[:16]
        / f"{safe}.{token[:12]}.observation_layer.json"
    )


def _asset_path(project_root: Path, entry: KoyoriProjectAssetEntry) -> Path | None:
    if entry.ownership != OWNERSHIP_INTERNAL:
        return None
    return (project_root / entry.locator.relative_path).resolve(strict=False)


def _find_exact_base_asset(
    store: KoyoriProjectAssetIndexStore,
    base_path: Path,
) -> KoyoriProjectAssetEntry:
    document = store.load()
    resolver = KoyoriProjectAssetResolver(store)
    matches: list[KoyoriProjectAssetEntry] = []
    for asset in document.index.assets:
        if asset.asset_kind != "saved_blueprint":
            continue
        try:
            resolution = resolver.resolve_asset(asset.asset_id)
        except Exception:
            continue
        if (
            resolution.status == RESOLUTION_RESOLVED
            and resolution.exact_identity_verified
            and resolution.resolved_path
            and Path(resolution.resolved_path).resolve(strict=False) == base_path
        ):
            matches.append(asset)
    if len(matches) != 1:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_ASSET_NOT_EXACTLY_INDEXED:"
            + str(len(matches))
        )
    return matches[0]


def _layer_entry_for_key(
    index: KoyoriProjectAssetIndex,
    *,
    base_sha: str,
    layer_key: str,
) -> KoyoriProjectAssetEntry | None:
    identity = _layer_identity(base_sha, layer_key).to_dict()
    matches = [
        item
        for item in index.assets
        if item.asset_kind == OBSERVATION_LAYER_ASSET_KIND
        and item.stable_identity.to_dict() == identity
    ]
    if len(matches) > 1:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_KEY_AMBIGUOUS:" + layer_key
        )
    return matches[0] if matches else None


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _layer_from_path(path: Path) -> ObservationAuthoringLayer:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_READ_FAILED:"
            + f"{type(exc).__name__}:{exc}"
        ) from exc
    try:
        return ObservationAuthoringLayer.from_dict(payload)
    except Exception as exc:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_PAYLOAD_INVALID:"
            + f"{type(exc).__name__}:{exc}"
        ) from exc


def upsert_project_observation_layer(
    project_manifest_path: str | Path,
    *,
    base_observation_path: str | Path,
    layer_key: str,
    target_observer_profile_id: str,
    coordinate_space: str,
    observers: Sequence[Mapping[str, Any]],
    expected_layer_revision: int,
    enabled: bool = True,
    display_name: str = "",
) -> ProjectObservationLayerUpsertResult:
    """Create/update one exact layer key without cloning the Base Observation."""

    if (
        isinstance(expected_layer_revision, bool)
        or not isinstance(expected_layer_revision, int)
        or expected_layer_revision < 0
    ):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_EXPECTED_REVISION_INVALID"
        )
    key = _validate_layer_key(layer_key)
    manifest = load_koyori_project_manifest(project_manifest_path)
    project_root = manifest.project_root
    base_path = Path(base_observation_path).expanduser().resolve(strict=False)
    if not base_path.is_file():
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_BLUEPRINT_MISSING"
        )
    try:
        base_path.relative_to(project_root)
    except ValueError:
        # External Base Blueprints remain supported by PJF2, but a layer stack
        # is still stored internally under the Project root.
        pass

    base_sha = _file_sha256(base_path)
    base_bytes_before = base_path.read_bytes()
    store = KoyoriProjectAssetIndexStore(manifest)
    base_asset = _find_exact_base_asset(store, base_path)

    current_document = store.load()
    current = current_document.index
    existing = _layer_entry_for_key(
        current,
        base_sha=base_sha,
        layer_key=key,
    )
    created = existing is None

    if existing is None:
        if expected_layer_revision != 0:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT:"
                f"expected={expected_layer_revision}:observed=0"
            )
        next_revision = 1
        relative = _layer_relative_path(base_sha, key)
        target = (project_root / relative).resolve(strict=False)
        asset_id = _layer_asset_id(base_sha, key)
    else:
        target = _asset_path(project_root, existing)
        if target is None:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_MUST_BE_INTERNAL"
            )
        if not target.is_file():
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_INDEXED_FILE_MISSING"
            )
        existing_layer = _layer_from_path(target)
        if existing_layer.base_observation_sha256 != base_sha:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_BASE_SHA_DRIFT"
            )
        observed_revision = _parse_revision(existing_layer.layer_revision)
        if observed_revision != expected_layer_revision:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT:"
                f"expected={expected_layer_revision}:observed={observed_revision}"
            )
        next_revision = observed_revision + 1
        relative = Path(existing.locator.relative_path)
        asset_id = existing.asset_id

    layer = ObservationAuthoringLayer.from_dict(
        {
            "schema": OBSERVATION_LAYER_SCHEMA,
            "contract": OBSERVATION_LAYER_CONTRACT,
            "layer_id": "observation_layer:" + key,
            "layer_revision": _revision_text(next_revision),
            "base_observation_sha256": "sha256:" + base_sha,
            "target_observer_profile_id": str(target_observer_profile_id or "").strip(),
            "coordinate_space": str(coordinate_space or "").strip(),
            "observers": [dict(item) for item in observers],
            "enabled": bool(enabled),
        }
    )
    payload = _json_bytes(layer.to_dict())
    payload_sha = sha256(payload).hexdigest()

    prospective_relationship_id = _layer_relationship_id(base_sha, key)
    if created:
        if any(item.asset_id == asset_id for item in current.assets):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_ASSET_ID_COLLISION"
            )
        if any(
            item.relationship_id == prospective_relationship_id
            for item in current.relationships
        ):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_RELATION_ID_COLLISION"
            )
    else:
        matching_relationships = [
            item
            for item in current.relationships
            if item.relationship_id == prospective_relationship_id
        ]
        if len(matching_relationships) != 1:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_RELATION_MISSING_OR_AMBIGUOUS"
            )
        existing_relation = matching_relationships[0]
        if (
            existing_relation.source_asset_id != asset_id
            or existing_relation.target_asset_id != base_asset.asset_id
            or str(dict(existing_relation.metadata).get("layer_key", "") or "") != key
            or str(dict(existing_relation.metadata).get("purpose", "") or "")
            != OBSERVATION_LAYER_RELATION_PURPOSE
        ):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_RELATION_DRIFT"
            )

    previous_bytes = target.read_bytes() if target.is_file() else None
    _atomic_write_bytes(target, payload)
    if _file_sha256(target) != payload_sha:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_WRITE_VERIFY_FAILED"
        )

    entry = KoyoriProjectAssetEntry(
        asset_id=asset_id,
        asset_kind=OBSERVATION_LAYER_ASSET_KIND,
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=_layer_identity(base_sha, key),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=relative.as_posix(),
        ),
        fingerprint={
            "sha256": "sha256:" + payload_sha,
            "layer_revision": int(next_revision),
            "base_observation_sha256": "sha256:" + base_sha,
        },
        authority=OBSERVATION_LAYER_AUTHORITY,
        display_name=str(display_name or key),
        tags=("observation", "layer"),
    )
    relationship = KoyoriProjectAssetRelationship(
        relationship_id=_layer_relationship_id(base_sha, key),
        relation_type=RELATION_GENERATED_FROM,
        source_asset_id=entry.asset_id,
        target_asset_id=base_asset.asset_id,
        metadata={
            "purpose": OBSERVATION_LAYER_RELATION_PURPOSE,
            "layer_key": key,
            "execution_authority": False,
        },
    )

    assets = list(current.assets)
    relationships = list(current.relationships)
    if created:
        assets.append(entry)
        relationships.append(relationship)
    else:
        assets = [
            entry if item.asset_id == existing.asset_id else item
            for item in assets
        ]

    next_index = KoyoriProjectAssetIndex(
        project_id=current.project_id,
        index_revision=current.index_revision + 1,
        assets=tuple(assets),
        relationships=tuple(relationships),
    )
    try:
        written = store.compare_and_swap_write(
            next_index,
            expected_revision=current.index_revision,
        )
    except Exception:
        try:
            if previous_bytes is None:
                target.unlink(missing_ok=True)
            else:
                _atomic_write_bytes(target, previous_bytes)
        finally:
            raise

    if base_path.read_bytes() != base_bytes_before:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_BLUEPRINT_MUTATED"
        )

    return ProjectObservationLayerUpsertResult(
        schema=PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
        contract=PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
        project_id=manifest.manifest.project_id,
        base_asset_id=base_asset.asset_id,
        base_observation_path=base_path.as_posix(),
        base_observation_sha256="sha256:" + base_sha,
        layer_key=key,
        layer_asset_id=entry.asset_id,
        layer_path=target.as_posix(),
        layer_revision=next_revision,
        layer_revision_text=layer.layer_revision,
        created=created,
        index_revision=written.index.index_revision,
    )


def upsert_project_meter_observation_layer(
    project_manifest_path: str | Path,
    *,
    base_observation_path: str | Path,
    measurement_key: str,
    target_rgb: Sequence[int],
    tolerance: int,
    sample_region: Mapping[str, Any],
) -> dict[str, Any]:
    """Create/update one Meter layer using the OL1 exact-key revision contract."""

    key = str(measurement_key or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", key):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_MEASUREMENT_KEY_INVALID"
        )
    if (
        not isinstance(target_rgb, Sequence)
        or isinstance(target_rgb, (str, bytes))
        or len(target_rgb) != 3
    ):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_TARGET_RGB_INVALID"
        )
    rgb: list[int] = []
    for raw in target_rgb:
        if isinstance(raw, bool):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_METER_TARGET_RGB_INVALID"
            )
        try:
            channel = int(raw)
        except (TypeError, ValueError) as exc:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_METER_TARGET_RGB_INVALID"
            ) from exc
        if channel < 0 or channel > 255:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_METER_TARGET_RGB_INVALID"
            )
        rgb.append(channel)

    if isinstance(tolerance, bool):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_TOLERANCE_INVALID"
        )
    try:
        exact_tolerance = int(tolerance)
    except (TypeError, ValueError) as exc:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_TOLERANCE_INVALID"
        ) from exc
    if exact_tolerance < 0 or exact_tolerance > 255:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_TOLERANCE_INVALID"
        )

    if not isinstance(sample_region, Mapping) or set(sample_region) != {
        "x",
        "y",
        "width",
        "height",
    }:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_SAMPLE_REGION_INVALID"
        )
    region: dict[str, int] = {}
    for name in ("x", "y", "width", "height"):
        raw = sample_region.get(name)
        if isinstance(raw, bool):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_METER_SAMPLE_REGION_INVALID"
            )
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_METER_SAMPLE_REGION_INVALID"
            ) from exc
        if value < 0 or value > 32768 or (
            name in {"width", "height"} and value < 1
        ):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_METER_SAMPLE_REGION_INVALID"
            )
        region[name] = value

    base = inspect_observation_layer_base(base_observation_path)
    if str(base.get("coordinate_space", "") or "") != "window_client":
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_METER_COORDINATE_SPACE_MISMATCH"
        )
    layer_key = "meter." + key.lower()
    stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_observation_path,
    )
    existing = next(
        (
            dict(item)
            for item in list(stack.get("layers", []) or [])
            if str(item.get("layer_key", "") or "") == layer_key
        ),
        None,
    )
    expected_revision = int(existing.get("layer_revision", 0) or 0) if existing else 0
    scene_path = f"measurements.{key}"
    observer_id = f"meter_{key}"
    upserted = upsert_project_observation_layer(
        project_manifest_path,
        base_observation_path=base_observation_path,
        layer_key=layer_key,
        target_observer_profile_id=str(
            base.get("observer_profile_resource_id", "") or ""
        ),
        coordinate_space="window_client",
        observers=[
            {
                "observer_id": observer_id,
                "observer_type": "rgb_region_coverage",
                "enabled": True,
                "params": {
                    "target_rgb": list(rgb),
                    "tolerance": exact_tolerance,
                    "sample_region": dict(region),
                },
                "output": {
                    "kind": "scalar_measurement",
                    "scene_path": scene_path,
                    "measurement_unit": "ratio",
                },
            }
        ],
        expected_layer_revision=expected_revision,
        display_name=f"Meter · {key}",
    )
    fresh_stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_observation_path,
    )
    return {
        "schema": PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
        "contract": PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
        "kind": "meter_observation_layer",
        "measurement_key": key,
        "scene_path": scene_path,
        "observer_id": observer_id,
        "observer_type": "rgb_region_coverage",
        "target_rgb": list(rgb),
        "tolerance": exact_tolerance,
        "sample_region": dict(region),
        "measurement_unit": "ratio",
        "base_observation_path": str(
            Path(base_observation_path).expanduser().resolve(strict=False)
        ),
        "base_observation_sha256": str(
            base.get("base_observation_sha256", "") or ""
        ),
        "observer_profile_resource_id": str(
            base.get("observer_profile_resource_id", "") or ""
        ),
        "coordinate_space": "window_client",
        "layer_key": layer_key,
        "layer_asset_id": upserted.layer_asset_id,
        "layer_path": upserted.layer_path,
        "layer_revision": upserted.layer_revision,
        "layer_revision_text": upserted.layer_revision_text,
        "created": upserted.created,
        "observation_layer_paths": list(
            fresh_stack.get("layer_paths", []) or []
        ),
        "base_blueprint_mutated": False,
        "base_observation_cloned": False,
        "model_authority_mutated": False,
        "runtime_model_admission_mutated": False,
        "runtime_authority": False,
    }



def upsert_project_patch_template_observation_layer(
    project_manifest_path: str | Path,
    *,
    base_observation_path: str | Path,
    template_key: str,
    template_rgb: Sequence[Sequence[Sequence[int]]],
    minimum_similarity: float = 0.98,
    anchor_tolerance: int = 24,
    search_region: Mapping[str, Any] | None = None,
    entity_role: str = "target",
) -> dict[str, Any]:
    """Create/update one rgb_patch_template layer on a stable Base Observation."""

    key = str(template_key or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", key):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_KEY_INVALID"
        )
    if (
        not isinstance(template_rgb, Sequence)
        or isinstance(template_rgb, (str, bytes))
        or not template_rgb
        or len(template_rgb) > 64
    ):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
        )
    normalized_template: list[list[list[int]]] = []
    row_width = 0
    for raw_row in template_rgb:
        if (
            not isinstance(raw_row, Sequence)
            or isinstance(raw_row, (str, bytes))
            or not raw_row
            or len(raw_row) > 64
        ):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
            )
        if row_width == 0:
            row_width = len(raw_row)
        elif len(raw_row) != row_width:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
            )
        row: list[list[int]] = []
        for raw_pixel in raw_row:
            if (
                not isinstance(raw_pixel, Sequence)
                or isinstance(raw_pixel, (str, bytes))
                or len(raw_pixel) != 3
            ):
                raise ProjectObservationLayerStackError(
                    "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
                )
            pixel: list[int] = []
            for raw_channel in raw_pixel:
                if isinstance(raw_channel, bool):
                    raise ProjectObservationLayerStackError(
                        "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
                    )
                try:
                    channel = int(raw_channel)
                except (TypeError, ValueError) as exc:
                    raise ProjectObservationLayerStackError(
                        "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
                    ) from exc
                if channel < 0 or channel > 255:
                    raise ProjectObservationLayerStackError(
                        "PROJECT_OBSERVATION_TEMPLATE_RGB_INVALID"
                    )
                pixel.append(channel)
            row.append(pixel)
        normalized_template.append(row)

    try:
        similarity = float(minimum_similarity)
    except (TypeError, ValueError) as exc:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_SIMILARITY_INVALID"
        ) from exc
    if similarity < 0.0 or similarity > 1.0:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_SIMILARITY_INVALID"
        )

    if isinstance(anchor_tolerance, bool):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_ANCHOR_TOLERANCE_INVALID"
        )
    try:
        exact_anchor_tolerance = int(anchor_tolerance)
    except (TypeError, ValueError) as exc:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_ANCHOR_TOLERANCE_INVALID"
        ) from exc
    if exact_anchor_tolerance < 0 or exact_anchor_tolerance > 255:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_ANCHOR_TOLERANCE_INVALID"
        )

    exact_search_region: dict[str, int] | None = None
    if search_region not in (None, {}, []):
        if not isinstance(search_region, Mapping) or set(search_region) != {
            "x",
            "y",
            "width",
            "height",
        }:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_TEMPLATE_SEARCH_REGION_INVALID"
            )
        exact_search_region = {}
        for name in ("x", "y", "width", "height"):
            raw = search_region.get(name)
            if isinstance(raw, bool):
                raise ProjectObservationLayerStackError(
                    "PROJECT_OBSERVATION_TEMPLATE_SEARCH_REGION_INVALID"
                )
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise ProjectObservationLayerStackError(
                    "PROJECT_OBSERVATION_TEMPLATE_SEARCH_REGION_INVALID"
                ) from exc
            if value < 0 or value > 32768 or (
                name in {"width", "height"} and value < 1
            ):
                raise ProjectObservationLayerStackError(
                    "PROJECT_OBSERVATION_TEMPLATE_SEARCH_REGION_INVALID"
                )
            exact_search_region[name] = value

    role = str(entity_role or "").strip()
    if role not in {"player", "target", "entity"}:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_ENTITY_ROLE_INVALID"
        )

    base = inspect_observation_layer_base(base_observation_path)
    if str(base.get("coordinate_space", "") or "") != "window_client":
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_TEMPLATE_COORDINATE_SPACE_MISMATCH"
        )

    layer_key = "template." + key.lower()
    stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_observation_path,
    )
    existing = next(
        (
            dict(item)
            for item in list(stack.get("layers", []) or [])
            if str(item.get("layer_key", "") or "") == layer_key
        ),
        None,
    )
    expected_revision = int(existing.get("layer_revision", 0) or 0) if existing else 0
    observer_id = f"template_{key}"
    upserted = upsert_project_observation_layer(
        project_manifest_path,
        base_observation_path=base_observation_path,
        layer_key=layer_key,
        target_observer_profile_id=str(
            base.get("observer_profile_resource_id", "") or ""
        ),
        coordinate_space="window_client",
        observers=[
            {
                "observer_id": observer_id,
                "observer_type": "rgb_patch_template",
                "enabled": True,
                "params": {
                    "template_rgb": normalized_template,
                    "minimum_similarity": similarity,
                    "anchor_tolerance": exact_anchor_tolerance,
                    "search_region": (
                        dict(exact_search_region)
                        if exact_search_region is not None
                        else None
                    ),
                },
                "output": {
                    "kind": "entity_position",
                    "entity_role": role,
                    "entity_id": key,
                },
            }
        ],
        expected_layer_revision=expected_revision,
        display_name=f"Template · {key}",
    )
    fresh_stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_observation_path,
    )
    template_sha256 = "sha256:" + sha256(
        json.dumps(
            normalized_template,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    return {
        "schema": PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
        "contract": PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
        "kind": "patch_template_observation_layer",
        "template_key": key,
        "template_sha256": template_sha256,
        "observer_id": observer_id,
        "observer_type": "rgb_patch_template",
        "entity_role": role,
        "entity_id": key,
        "template_width": int(row_width),
        "template_height": int(len(normalized_template)),
        "minimum_similarity": similarity,
        "anchor_tolerance": exact_anchor_tolerance,
        "search_region": dict(exact_search_region or {}),
        "base_observation_path": Path(base_observation_path).expanduser().resolve(strict=False).as_posix(),
        "base_observation_sha256": str(
            base.get("base_observation_sha256", "") or ""
        ),
        "observer_profile_resource_id": str(
            base.get("observer_profile_resource_id", "") or ""
        ),
        "coordinate_space": "window_client",
        "layer_key": layer_key,
        "layer_asset_id": upserted.layer_asset_id,
        "layer_path": upserted.layer_path,
        "layer_revision": upserted.layer_revision,
        "layer_revision_text": upserted.layer_revision_text,
        "created": upserted.created,
        "observation_layer_paths": list(
            fresh_stack.get("layer_paths", []) or []
        ),
        "base_blueprint_mutated": False,
        "base_observation_cloned": False,
        "model_authority_mutated": False,
        "runtime_model_admission_mutated": False,
        "runtime_authority": False,
    }

def inspect_project_observation_layer_stack(
    project_manifest_path: str | Path,
    *,
    base_observation_path: str | Path,
) -> dict[str, Any]:
    """Resolve one Base Observation's exact, portable ordered layer stack."""

    manifest = load_koyori_project_manifest(project_manifest_path)
    store = KoyoriProjectAssetIndexStore(manifest)
    resolver = KoyoriProjectAssetResolver(store)
    base_path = Path(base_observation_path).expanduser().resolve(strict=False)
    if not base_path.is_file():
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_BLUEPRINT_MISSING"
        )
    base_sha = _file_sha256(base_path)
    base_asset = _find_exact_base_asset(store, base_path)
    document = store.load()

    relations = [
        item
        for item in document.index.relationships
        if item.relation_type == RELATION_GENERATED_FROM
        and item.target_asset_id == base_asset.asset_id
        and str(dict(item.metadata).get("purpose", "") or "")
        == OBSERVATION_LAYER_RELATION_PURPOSE
    ]
    assets_by_id = {item.asset_id: item for item in document.index.assets}
    rows: list[dict[str, Any]] = []
    for relation in relations:
        asset = assets_by_id.get(relation.source_asset_id)
        if asset is None or asset.asset_kind != OBSERVATION_LAYER_ASSET_KIND:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_RELATION_ASSET_INVALID"
            )
        resolution = resolver.resolve_asset(asset.asset_id)
        if (
            resolution.status != RESOLUTION_RESOLVED
            or not resolution.exact_identity_verified
            or not resolution.resolved_path
        ):
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_ASSET_NOT_EXACTLY_RESOLVED:"
                + asset.asset_id
            )
        path = Path(resolution.resolved_path).resolve(strict=False)
        layer = _layer_from_path(path)
        identity = dict(asset.stable_identity.identity)
        layer_key = str(identity.get("layer_key", "") or "")
        expected_base = str(identity.get("base_observation_sha256", "") or "")
        if expected_base != "sha256:" + base_sha:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_INDEX_BASE_SHA_MISMATCH"
            )
        if layer.base_observation_sha256 != base_sha:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_PAYLOAD_BASE_SHA_MISMATCH"
            )
        revision = _parse_revision(layer.layer_revision)
        if int(dict(asset.fingerprint).get("layer_revision", -1)) != revision:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_INDEX_REVISION_MISMATCH"
            )
        if str(dict(relation.metadata).get("layer_key", "") or "") != layer_key:
            raise ProjectObservationLayerStackError(
                "PROJECT_OBSERVATION_LAYER_RELATION_KEY_MISMATCH"
            )
        authoring_overlays: list[dict[str, Any]] = []
        for observer in layer.observers:
            if not isinstance(observer, Mapping):
                continue
            observer_type = str(observer.get("observer_type", "") or "").strip()
            observer_id = str(observer.get("observer_id", "") or "").strip()
            params = (
                dict(observer.get("params") or {})
                if isinstance(observer.get("params"), Mapping)
                else {}
            )
            rect: dict[str, int] | None = None
            overlay_kind = ""
            if observer_type == "rgb_region_coverage":
                region = params.get("sample_region")
                if isinstance(region, Mapping):
                    try:
                        candidate = {
                            name: int(region.get(name, 0) or 0)
                            for name in ("x", "y", "width", "height")
                        }
                    except (TypeError, ValueError):
                        candidate = {}
                    if (
                        set(candidate) == {"x", "y", "width", "height"}
                        and candidate["width"] > 0
                        and candidate["height"] > 0
                    ):
                        rect = candidate
                        overlay_kind = "meter_region"
            elif observer_type == "rgb_patch_template":
                region = params.get("search_region")
                if isinstance(region, Mapping):
                    try:
                        candidate = {
                            name: int(region.get(name, 0) or 0)
                            for name in ("x", "y", "width", "height")
                        }
                    except (TypeError, ValueError):
                        candidate = {}
                    if (
                        set(candidate) == {"x", "y", "width", "height"}
                        and candidate["width"] > 0
                        and candidate["height"] > 0
                    ):
                        rect = candidate
                        overlay_kind = "template_search_region"
            if rect is not None:
                authoring_overlays.append(
                    {
                        "overlay_kind": overlay_kind,
                        "layer_key": layer_key,
                        "layer_revision": revision,
                        "observer_id": observer_id,
                        "observer_type": observer_type,
                        "coordinate_space": layer.coordinate_space,
                        "coordinate_rect": [
                            rect["x"],
                            rect["y"],
                            rect["width"],
                            rect["height"],
                        ],
                        "enabled": bool(layer.enabled),
                        "label": (
                            f"Meter · {layer_key.removeprefix('meter.')} · r{revision}"
                            if overlay_kind == "meter_region"
                            else f"Template search · {layer_key.removeprefix('template.')} · r{revision}"
                        ),
                    }
                )
        observer_types = sorted(
            {
                str(item.get("observer_type", "") or "").strip()
                for item in layer.observers
                if isinstance(item, Mapping)
                and str(item.get("observer_type", "") or "").strip()
            }
        )
        if observer_types == ["rgb_region_coverage"]:
            layer_kind = "meter"
        elif observer_types == ["rgb_patch_template"]:
            layer_kind = "template"
        else:
            layer_kind = "mixed"
        rows.append(
            {
                "layer_key": layer_key,
                "layer_kind": layer_kind,
                "display_name": str(asset.display_name or layer_key),
                "layer_revision": revision,
                "layer_revision_text": layer.layer_revision,
                "layer_asset_id": asset.asset_id,
                "path": path.as_posix(),
                "sha256": str(dict(asset.fingerprint).get("sha256", "") or ""),
                "enabled": bool(layer.enabled),
                "coordinate_space": layer.coordinate_space,
                "target_observer_profile_id": layer.target_observer_profile_id,
                "observer_count": len(layer.observers),
                "observer_types": observer_types,
                "authoring_overlays": authoring_overlays,
            }
        )

    rows.sort(key=lambda item: item["layer_key"])
    keys = [item["layer_key"] for item in rows]
    if len(keys) != len(set(keys)):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_STACK_KEY_DUPLICATE"
        )
    return {
        "schema": PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
        "contract": PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
        "project_id": manifest.manifest.project_id,
        "base_asset_id": base_asset.asset_id,
        "base_observation_path": base_path.as_posix(),
        "base_observation_sha256": "sha256:" + base_sha,
        "layer_count": len(rows),
        "enabled_layer_count": sum(1 for item in rows if item["enabled"]),
        "disabled_layer_count": sum(1 for item in rows if not item["enabled"]),
        "ordering": "layer_key_ascending",
        "manual_reordering_supported": False,
        "layers": rows,
        "layer_paths": [item["path"] for item in rows if item["enabled"]],
        "authoring_overlays": [
            dict(overlay)
            for item in rows
            if item["enabled"]
            for overlay in list(item.get("authoring_overlays", []) or [])
            if isinstance(overlay, Mapping)
        ],
        "base_blueprint_mutated": False,
        "base_observation_cloned": False,
        "model_authority_mutated": False,
        "runtime_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }



def copy_project_observation_layers_to_base(
    project_manifest_path: str | Path, *, source_base_path: str | Path,
    target_base_path: str | Path, expected_source_stack: Mapping[str, Any],
    human_confirmed: bool,
) -> dict[str, Any]:
    """Copy typed layers to a separately adopted base; preserve every old asset.

    Uses the existing keyed Layer Owner. Existing destination keys must be
    exactly equivalent; no overwrite, silent flattening or model authority.
    The destination must be registered before this call, but need not be the
    selected Observation. A failed copy never requires selecting a partial stack.
    """
    if human_confirmed is not True:
        raise ProjectObservationLayerStackError("PROJECT_OBSERVATION_LAYER_COPY_CONFIRMATION_REQUIRED")
    def check_source() -> dict[str, Any]:
        current = inspect_project_observation_layer_stack(project_manifest_path, base_observation_path=source_base_path)
        if current != dict(expected_source_stack):
            raise ProjectObservationLayerStackError("PROJECT_OBSERVATION_LAYER_COPY_SOURCE_CHANGED")
        return current
    source = check_source()
    target = inspect_project_observation_layer_stack(project_manifest_path, base_observation_path=target_base_path)
    source_base = inspect_observation_layer_base(source_base_path)
    target_base = inspect_observation_layer_base(target_base_path)
    for key in ("coordinate_space", "observer_profile_resource_id"):
        if source_base.get(key) != target_base.get(key):
            raise ProjectObservationLayerStackError("PROJECT_OBSERVATION_LAYER_COPY_BASE_INCOMPATIBLE")
    existing = {r["layer_key"]: r for r in target["layers"]}
    if set(existing) - {r["layer_key"] for r in source["layers"]}:
        raise ProjectObservationLayerStackError("PROJECT_OBSERVATION_LAYER_COPY_TARGET_CONFLICT")
    pending = []
    for row in source["layers"]:
        path = Path(row["path"])
        if _file_sha256(path) != str(row["sha256"]).removeprefix("sha256:"):
            raise ProjectObservationLayerStackError("PROJECT_OBSERVATION_LAYER_COPY_SOURCE_CHANGED")
        layer = _layer_from_path(path)
        if row["layer_key"] in existing:
            other = _layer_from_path(Path(existing[row["layer_key"]]["path"]))
            if replace(other, base_observation_sha256=layer.base_observation_sha256,
                    layer_revision=layer.layer_revision) != layer:
                raise ProjectObservationLayerStackError("PROJECT_OBSERVATION_LAYER_COPY_TARGET_CONFLICT")
        else:
            pending.append((row, layer))
    for row, layer in pending:
        check_source()
        upsert_project_observation_layer(project_manifest_path, base_observation_path=target_base_path,
            layer_key=row["layer_key"], target_observer_profile_id=layer.target_observer_profile_id,
            coordinate_space=layer.coordinate_space, observers=layer.observers,
            expected_layer_revision=0, enabled=layer.enabled, display_name=row["display_name"])
    check_source()
    result = inspect_project_observation_layer_stack(project_manifest_path, base_observation_path=target_base_path)
    from automation_studio.blueprint_v2 import load_blueprint_v2
    from automation_studio.observation_layer_composition import compose_observation_authoring_layers
    from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview
    from automation_studio.nodes.builtin import default_registry
    composed, _ = compose_observation_authoring_layers(load_blueprint_v2(target_base_path),
        source_blueprint_path=target_base_path, layer_paths=result["layer_paths"])
    compile_blueprint_authoring_preview(composed, default_registry(), source_path=Path(target_base_path))
    return result


def set_project_observation_layer_enabled(
    project_manifest_path: str | Path,
    *,
    base_observation_path: str | Path,
    layer_key: str,
    expected_layer_revision: int,
    enabled: bool,
) -> dict[str, Any]:
    """Toggle one exact Project Observation Layer through its typed revision seam.

    This is product-owned Layer payload mutation, not Qt JSON editing. A real
    state change advances the existing layer revision in place; a no-op returns
    the current stack without churning identity or bytes.
    """

    if not isinstance(enabled, bool):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_ENABLED_BOOL_REQUIRED"
        )
    if (
        isinstance(expected_layer_revision, bool)
        or not isinstance(expected_layer_revision, int)
        or expected_layer_revision <= 0
    ):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_EXPECTED_REVISION_INVALID"
        )
    key = _validate_layer_key(layer_key)
    stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_observation_path,
    )
    current_row = next(
        (
            dict(item)
            for item in list(stack.get("layers", []) or [])
            if str(item.get("layer_key", "") or "") == key
        ),
        None,
    )
    if current_row is None:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_NOT_FOUND:" + key
        )
    observed_revision = int(current_row.get("layer_revision", 0) or 0)
    if observed_revision != int(expected_layer_revision):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT:"
            f"expected={expected_layer_revision}:observed={observed_revision}"
        )
    current_enabled = bool(current_row.get("enabled", False))
    if current_enabled == enabled:
        return {
            "schema": PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
            "contract": PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
            "operation": "set_enabled",
            "changed": False,
            "layer_key": key,
            "layer_revision": observed_revision,
            "enabled": current_enabled,
            "stack": stack,
            "base_blueprint_mutated": False,
            "model_authority_mutated": False,
            "runtime_authority": False,
        }

    manifest = load_koyori_project_manifest(project_manifest_path)
    store = KoyoriProjectAssetIndexStore(manifest)
    base_path = Path(base_observation_path).expanduser().resolve(strict=False)
    base_sha = _file_sha256(base_path)
    document = store.load()
    asset = _layer_entry_for_key(
        document.index,
        base_sha=base_sha,
        layer_key=key,
    )
    if asset is None:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_NOT_FOUND:" + key
        )
    target = _asset_path(manifest.project_root, asset)
    if target is None or not target.is_file():
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_INDEXED_FILE_MISSING"
        )
    layer = _layer_from_path(target)
    exact_revision = _parse_revision(layer.layer_revision)
    if exact_revision != observed_revision:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT:"
            f"expected={observed_revision}:observed={exact_revision}"
        )

    updated = upsert_project_observation_layer(
        project_manifest_path,
        base_observation_path=base_path,
        layer_key=key,
        target_observer_profile_id=layer.target_observer_profile_id,
        coordinate_space=layer.coordinate_space,
        observers=[dict(item) for item in layer.observers],
        expected_layer_revision=exact_revision,
        enabled=enabled,
        display_name=asset.display_name,
    )
    fresh_stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_path,
    )
    return {
        "schema": PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
        "contract": PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
        "operation": "set_enabled",
        "changed": True,
        "layer_key": key,
        "layer_revision": updated.layer_revision,
        "enabled": enabled,
        "stack": fresh_stack,
        "base_blueprint_mutated": False,
        "model_authority_mutated": False,
        "runtime_authority": False,
    }


def delete_project_observation_layer(
    project_manifest_path: str | Path,
    *,
    base_observation_path: str | Path,
    layer_key: str,
    expected_layer_revision: int,
) -> dict[str, Any]:
    """Delete one exact Project Layer asset + relationship with CAS semantics.

    The payload file is first moved to a same-directory tombstone, then the PJF2
    index CAS removes the exact asset/relationship. If CAS fails, the payload is
    restored. A successful delete never mutates the stable Base Observation.
    """

    key = _validate_layer_key(layer_key)
    if (
        isinstance(expected_layer_revision, bool)
        or not isinstance(expected_layer_revision, int)
        or expected_layer_revision <= 0
    ):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_EXPECTED_REVISION_INVALID"
        )

    manifest = load_koyori_project_manifest(project_manifest_path)
    project_root = manifest.project_root
    base_path = Path(base_observation_path).expanduser().resolve(strict=False)
    if not base_path.is_file():
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_BLUEPRINT_MISSING"
        )
    base_bytes_before = base_path.read_bytes()
    base_sha = _file_sha256(base_path)
    store = KoyoriProjectAssetIndexStore(manifest)
    base_asset = _find_exact_base_asset(store, base_path)
    current_document = store.load()
    current = current_document.index
    asset = _layer_entry_for_key(
        current,
        base_sha=base_sha,
        layer_key=key,
    )
    if asset is None:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_NOT_FOUND:" + key
        )
    target = _asset_path(project_root, asset)
    if target is None or not target.is_file():
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_INDEXED_FILE_MISSING"
        )
    layer = _layer_from_path(target)
    observed_revision = _parse_revision(layer.layer_revision)
    if observed_revision != expected_layer_revision:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT:"
            f"expected={expected_layer_revision}:observed={observed_revision}"
        )
    if layer.base_observation_sha256 != base_sha:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_SHA_DRIFT"
        )

    related = [
        item
        for item in current.relationships
        if item.source_asset_id == asset.asset_id
        or item.target_asset_id == asset.asset_id
    ]
    expected_relation_id = _layer_relationship_id(base_sha, key)
    if (
        len(related) != 1
        or related[0].relationship_id != expected_relation_id
        or related[0].source_asset_id != asset.asset_id
        or related[0].target_asset_id != base_asset.asset_id
        or str(dict(related[0].metadata).get("purpose", "") or "")
        != OBSERVATION_LAYER_RELATION_PURPOSE
    ):
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_DELETE_REFERENCED_OR_RELATION_DRIFT"
        )

    fd, tombstone_name = tempfile.mkstemp(
        prefix=f".{target.name}.delete.",
        suffix=".tmp",
        dir=target.parent,
    )
    os.close(fd)
    tombstone = Path(tombstone_name)
    tombstone.unlink(missing_ok=True)
    os.replace(target, tombstone)

    next_index = KoyoriProjectAssetIndex(
        project_id=current.project_id,
        index_revision=current.index_revision + 1,
        assets=tuple(
            item for item in current.assets
            if item.asset_id != asset.asset_id
        ),
        relationships=tuple(
            item for item in current.relationships
            if item.relationship_id != expected_relation_id
        ),
    )
    try:
        written = store.compare_and_swap_write(
            next_index,
            expected_revision=current.index_revision,
        )
    except Exception:
        os.replace(tombstone, target)
        raise

    payload_cleanup_error = ""
    try:
        tombstone.unlink(missing_ok=True)
    except OSError as exc:
        # Product deletion is already committed by exact PJF2 CAS. A hidden
        # tombstone is not a discoverable Layer asset; report cleanup only.
        payload_cleanup_error = f"{type(exc).__name__}:{exc}"

    if base_path.read_bytes() != base_bytes_before:
        raise ProjectObservationLayerStackError(
            "PROJECT_OBSERVATION_LAYER_BASE_BLUEPRINT_MUTATED"
        )

    fresh_stack = inspect_project_observation_layer_stack(
        project_manifest_path,
        base_observation_path=base_path,
    )
    return {
        "schema": PROJECT_OBSERVATION_LAYER_STACK_SCHEMA,
        "contract": PROJECT_OBSERVATION_LAYER_STACK_CONTRACT,
        "operation": "delete",
        "deleted": True,
        "layer_key": key,
        "deleted_layer_revision": observed_revision,
        "deleted_layer_asset_id": asset.asset_id,
        "index_revision": written.index.index_revision,
        "payload_cleanup_error": payload_cleanup_error,
        "stack": fresh_stack,
        "base_blueprint_mutated": False,
        "model_authority_mutated": False,
        "runtime_authority": False,
    }


def project_observation_layer_stack_authority_facts() -> dict[str, bool]:
    return {
        "project_layer_payload_authority": True,
        "exact_keyed_upsert_authority": True,
        "layer_revision_authority": True,
        "layer_enable_disable_authority": True,
        "layer_delete_authority": True,
        "pjf2_index_metadata_mutation": True,
        "base_blueprint_mutation_authority": False,
        "base_observation_clone_authority": False,
        "model_binding_authority": False,
        "model_approval_authority": False,
        "runtime_model_admission_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }


__all__ = [
    "OBSERVATION_LAYER_ASSET_KIND",
    "PROJECT_OBSERVATION_LAYER_STACK_CONTRACT",
    "PROJECT_OBSERVATION_LAYER_STACK_SCHEMA",
    "ProjectObservationLayerStackError",
    "ProjectObservationLayerUpsertResult",
    "delete_project_observation_layer",
    "copy_project_observation_layers_to_base",
    "inspect_project_observation_layer_stack",
    "project_observation_layer_stack_authority_facts",
    "set_project_observation_layer_enabled",
    "upsert_project_observation_layer",
    "upsert_project_meter_observation_layer",
    "upsert_project_patch_template_observation_layer",
]
