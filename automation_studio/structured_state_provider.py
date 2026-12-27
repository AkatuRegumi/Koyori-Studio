"""Independent read-only structured evidence (file or opt-in process).

Observations carry their own producer revision and time. Positions can be pixel-space
or explicitly referenced world XY; no pixel projection is implied. Producer
timestamps are UTC Unix milliseconds on this machine. The reader pairs UTC
and monotonic time at read completion, then subtracts the producer's age.
Repeated revisions retain their first mapping and cannot renew expiry.

Snapshot v1: schema, provider_id, provider_version, generation, sequence,
produced_at_unix_ms, valid_for_ms, coordinate_space, window_hwnd, capture_region,
content_size, plus author-mapped entity objects. Screen points are absolute;
world positions additionally declare coordinate_reference (namespace, frame,
unit, orthogonal XY axes and origin), pinned by the saved observer profile.
window_client points use the declared source window and client geometry. Mixed
visual observations must have matching geometry before evidence can be combined.
The producer must publish a complete snapshot atomically (replace the file).
Declared provenance is not proof of physical causality or controlled-player
identity. No absence assertion, input authority, or direct SceneState writes.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Mapping

OBSERVER_TYPE = "structured_state_file"
MEMORY_OBSERVER_TYPE = "structured_state_memory"
SNAPSHOT_SCHEMA = "structured_state_snapshot_v1"
READER_ID = "koyori.structured_state_file"
READ_CAPABILITY = "snapshot.read"


def _snapshot_read_clock() -> dict[str, float]:
    """Pair read completion with the producer's precise UTC clock on Windows."""
    monotonic = time.monotonic()
    if sys.platform == "win32":
        import ctypes
        stamp = ctypes.c_uint64()
        precise_time = ctypes.WinDLL("kernel32").GetSystemTimePreciseAsFileTime
        precise_time.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
        precise_time.restype = None
        precise_time(ctypes.byref(stamp))
        unix_ms = (stamp.value - 116444736000000000) / 10000
    else:
        unix_ms = time.time_ns() / 1_000_000
    return {"monotonic": monotonic, "unix_ms": unix_ms}


def validate_observer_params(
    params: Mapping[str, Any],
    observer_type=OBSERVER_TYPE,
    *,
    output_kind: str = "entity_position",
) -> dict[str, Any]:
    allowed = {
        "path", "provider_id", "provider_version", "source_entity_id", "entity_path",
        "entities_path", "x_path", "coordinate_reference", "y_path", "id_path",
        "confidence_path", "coordinate_space", "max_age_ms", "process",
        "availability_path", "source_identity_match", "bbox_path", "width_path",
        "height_path", "class_label_path", "attributes_paths", "max_entities",
        "authoritative_absence_when_empty", "value_path",
    }
    if set(params) - allowed:
        raise ValueError("structured_state_file: unsupported parameters")
    result = dict(params)
    for name in ("provider_id", "provider_version"):
        if not isinstance(result.get(name), str) or not result[name].strip():
            raise ValueError(f"structured_state_file: {name} required")
    if output_kind in {"scalar_measurement", "presence_flag"}:
        if not isinstance(result.get("value_path"), str) or not result["value_path"].strip():
            raise ValueError(f"structured_state_file: value_path required for {output_kind}")
        if "confidence_path" in result and (not isinstance(result["confidence_path"], str) or not result["confidence_path"].strip()):
            raise ValueError("structured_state_file: confidence_path must be a non-empty string")
        if "entity_path" in result or "entities_path" in result:
            raise ValueError(f"structured_state_file: entity_path/entities_path forbidden for {output_kind}")
    elif output_kind == "entity_position":
        has_single = bool(isinstance(result.get("entity_path"), str) and result["entity_path"].strip())
        has_batch = bool(isinstance(result.get("entities_path"), str) and result["entities_path"].strip())
        if has_single == has_batch:
            raise ValueError("structured_state_file: exactly one of entity_path or entities_path required")
        required_fields = ("x_path", "y_path", "id_path", "confidence_path")
        if has_single:
            required_fields = ("source_entity_id", "entity_path", *required_fields)
        for name in required_fields:
            if not isinstance(result.get(name), str) or not result[name].strip():
                raise ValueError(f"structured_state_file: {name} required")
        if has_batch:
            if "source_entity_id" in result and (not isinstance(result["source_entity_id"], str) or not result["source_entity_id"].strip()):
                raise ValueError("structured_state_file: source_entity_id must be a non-empty string")
            max_entities = result.get("max_entities", 128)
            if type(max_entities) is not int or not 1 <= max_entities <= 256:
                raise ValueError("structured_state_file: max_entities must be an int in [1, 256]")
            result["max_entities"] = max_entities
            if "authoritative_absence_when_empty" in result:
                result["authoritative_absence_when_empty"] = bool(result["authoritative_absence_when_empty"])
            for opt_str in ("bbox_path", "width_path", "height_path", "class_label_path"):
                if opt_str in result and (not isinstance(result[opt_str], str) or not result[opt_str].strip()):
                    raise ValueError(f"structured_state_file: {opt_str} must be a non-empty string")
            if ("width_path" in result) != ("height_path" in result):
                raise ValueError("structured_state_file: width_path and height_path must be paired")
            if "attributes_paths" in result:
                raw_attrs = result["attributes_paths"]
                if not isinstance(raw_attrs, Mapping) or len(raw_attrs) > 16:
                    raise ValueError("structured_state_file: attributes_paths must be a mapping with <= 16 entries")
                normalized_attrs: dict[str, str] = {}
                for k, v in raw_attrs.items():
                    if not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip():
                        raise ValueError("structured_state_file: attributes_paths keys and paths must be non-empty strings")
                    normalized_attrs[k.strip()] = v.strip()
                result["attributes_paths"] = normalized_attrs
    else:
        raise ValueError(f"structured_state_file: unsupported output kind: {output_kind}")
    if observer_type == MEMORY_OBSERVER_TYPE:
        from automation_studio.authorized_process_memory import validate_process_config
        result['process']=validate_process_config(result['process'])
        if 'path' in result:raise ValueError('memory observer cannot read file snapshots')
    elif not isinstance(result.get('path'),str) or not Path(result['path']).is_absolute():
        raise ValueError("structured_state_file: path must be absolute")
    if 'availability_path' in result and (not isinstance(result['availability_path'],str) or not result['availability_path'].strip()):
        raise ValueError('availability_path must be a non-empty field path')
    if result.get('source_identity_match','exact') not in ('exact','prefix'):
        raise ValueError('unsupported source identity match')
    from automation_studio.position_reference import POSITION_SPACES, coordinate_reference
    if result.get("coordinate_space") not in POSITION_SPACES:
        raise ValueError("structured_state_file: screen/window_client/world required")
    reference = coordinate_reference(result["coordinate_space"], result.get("coordinate_reference"))
    if reference:
        result["coordinate_reference"] = reference
    age = result.get("max_age_ms", 1000)
    if type(age) is not int or not 1 <= age <= 120000:
        raise ValueError("structured_state_file: invalid max_age_ms")
    result["max_age_ms"] = age
    return result


def _field(value: Mapping[str, Any], path: str) -> Any:
    for part in path.split("."):
        value = value[part]
    return value


def _optional_field(value: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    cur: Any = value
    for part in path.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _extract_bbox(entity: Mapping[str, Any], p: Mapping[str, Any], x: float, y: float) -> tuple[int, int, int, int]:
    if p.get("bbox_path"):
        found, raw = _optional_field(entity, p["bbox_path"])
        if found and raw is not None:
            if isinstance(raw, Mapping):
                vals = (raw["x"], raw["y"], raw["width"], raw["height"])
            elif isinstance(raw, (list, tuple)) and len(raw) == 4:
                vals = tuple(raw)
            else:
                raise ValueError("entity_bbox_invalid")
            if any(type(v) not in (int, float) or not math.isfinite(v) for v in vals) or vals[2] <= 0 or vals[3] <= 0:
                raise ValueError("entity_bbox_invalid")
            return (int(round(vals[0])), int(round(vals[1])), max(1, int(round(vals[2]))), max(1, int(round(vals[3]))))
    if p.get("width_path") and p.get("height_path"):
        fw, rw = _optional_field(entity, p["width_path"])
        fh, rh = _optional_field(entity, p["height_path"])
        if fw and fh and rw is not None and rh is not None:
            if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in (rw, rh)):
                raise ValueError("entity_bbox_invalid")
            return (int(round(x - rw / 2.0)), int(round(y - rh / 2.0)), max(1, int(round(rw))), max(1, int(round(rh))))
    return (int(round(x)), int(round(y)), 1, 1)


def _extract_attributes(entity: Mapping[str, Any], attr_paths: Mapping[str, str] | None) -> dict[str, Any]:
    if not attr_paths:
        return {}
    attrs: dict[str, Any] = {}
    for key, path in attr_paths.items():
        found, val = _optional_field(entity, path)
        if not found or val is None:
            continue
        if type(val) is bool:
            attrs[key] = val
        elif type(val) in (int, float):
            if not math.isfinite(val):
                raise ValueError(f"entity_attribute_invalid:{key}")
            attrs[key] = float(val) if type(val) is float else int(val)
        elif isinstance(val, str):
            if len(val) > 128:
                raise ValueError(f"entity_attribute_too_long:{key}")
            attrs[key] = val
        else:
            raise ValueError(f"entity_attribute_type_unsupported:{key}")
    return attrs


class FileStructuredStateObserver:
    """One read per locator/observation cycle, through the existing bounded host.

    Only revision consumption is retained here, not entities/tracks/SceneState.
    Unchanged snapshots produce no new evidence; Temporal owns any retention.
    """

    def __init__(self) -> None:
        from automation_studio.external_integration_host import (
            BoundedExternalIntegrationHost, ExternalIntegrationWorkerSpec,
            ExternalCapabilityPolicyRule,
        )
        self.host = BoundedExternalIntegrationHost([ExternalIntegrationWorkerSpec(
            provider_id=READER_ID, adapter_id="file_json_v1",
            worker_argv=("{python}", "-S", "-B", "-u", "-m", "automation_studio.structured_state_provider", "--serve"),
            capability_policy=(ExternalCapabilityPolicyRule(READ_CAPABILITY, "read_snapshot", "OBSERVE"),),
            reuse_read_only_worker=True,
        ), ExternalIntegrationWorkerSpec(
            provider_id='koyori.structured_state_memory', adapter_id='published_process_json_v1',
            worker_argv=('{python}','-S','-B','-u','-m','automation_studio.authorized_process_memory','--serve'),
            capability_policy=(ExternalCapabilityPolicyRule(READ_CAPABILITY,'read_snapshot','OBSERVE'),),
            reuse_read_only_worker=True,
        )])
        self._reads: dict[str, tuple[tuple, Any]] = {}
        self._revisions: dict[tuple, tuple[int, int, str]] = {}
        self._stream_observed_at: dict[tuple, float] = {}
        self._consumed: dict[tuple, tuple[int, int]] = {}
        self._identities: dict[tuple, dict[str, Any]] = {}

    def close(self) -> None:
        self.host.close()

    def __call__(self, frame, profile):
        return self._observe(frame, profile)

    def observe_source(self, profile, *, run_id, observation_id):
        return self._observe(None, profile, request_context=(run_id, observation_id))

    def _observe(self, frame, profile, request_context=None):
        from automation_studio.external_integration import (
            ExternalInvocationRequest, EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
        )
        from automation_studio.unified_perception import ObserverInstanceResult, ObserverResult

        p = profile.params
        memory = profile.observer_type == MEMORY_OBSERVER_TYPE
        locator = json.dumps(p['process'],sort_keys=True) if memory else p['path']
        reader_id = 'koyori.structured_state_memory' if memory else READER_ID
        stream = (locator, p["provider_id"], p["provider_version"])
        consumer = (stream, profile.observer_id)
        frame_key = request_context if frame is None else (frame.materialization_id, frame.source_generation, frame.frame_id)
        metadata = dict(self._identities.get(consumer, self._identities.get(stream, {})))

        def reject(reason):
            return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                                  reason=reason, component_extraction_complete=False,
                                  source_metadata={"structured_state": metadata} if metadata else {})

        cached = self._reads.get(locator)
        if cached is None or cached[0] != frame_key:
            response = self.host.invoke(ExternalInvocationRequest(
                request_id="state_" + hashlib.sha256(repr((stream, frame_key)).encode()).hexdigest()[:24],
                run_id=str(request_context[0] if frame is None else frame.materialization_id), provider_id=reader_id,
                capability_id=READ_CAPABILITY, invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
                arguments={'process':p['process']} if memory else {"path": p["path"]}, timeout_ms=1000,
            ))
            self._reads[locator] = (frame_key, response)
        else:
            response = cached[1]
        if response.status != "SUCCEEDED":
            return reject((response.error_code or "structured_state_read_failed") + ":" + response.detail)
        data = response.structured_content["snapshot"]
        digest = response.structured_content["sha256"]
        try:
            if data["schema"] != SNAPSHOT_SCHEMA:
                raise ValueError("schema_mismatch")
            if (data["provider_id"], data["provider_version"]) != stream[1:]:
                raise ValueError("provider_identity_mismatch")
            generation, sequence = data["generation"], data["sequence"]
            if any(type(v) is not int or v < 1 for v in (generation, sequence)):
                raise ValueError("revision_invalid")
            if data["coordinate_space"] != p["coordinate_space"]:
                raise ValueError("coordinate_space_mismatch")
            from automation_studio.position_reference import coordinate_reference
            reference = coordinate_reference(data["coordinate_space"], data.get("coordinate_reference"))
            if reference != p.get("coordinate_reference", {}):
                raise ValueError("coordinate_reference_mismatch")
            if frame is not None and p["coordinate_space"] != "world" and frame.coordinate_space != p["coordinate_space"]:
                raise ValueError("observation_coordinate_space_mismatch")
            if type(data["window_hwnd"]) is not int or data["window_hwnd"] < 0:
                raise ValueError("window_identity_mismatch")
            if memory and data["window_hwnd"] != p['process']['window_hwnd']:
                raise ValueError("window_identity_mismatch")
            if frame is not None:
                if (data["window_hwnd"] != int(dict(frame.metadata).get("captured_window_hwnd", 0))
                        or data["capture_region"] != list(frame.capture_region) or data["content_size"] != list(frame.content_size)):
                    raise ValueError("capture_geometry_or_window_identity_mismatch")
            produced_ms, ttl = data["produced_at_unix_ms"], data["valid_for_ms"]
            if (type(produced_ms) not in (int, float) or not math.isfinite(produced_ms)
                    or type(ttl) is not int or ttl <= 0):
                raise ValueError("timestamp_invalid")
            read_clock = response.structured_content["read_clock"]
            age_ms = read_clock["unix_ms"] - produced_ms
            if age_ms < 0:
                raise ValueError("timestamp_in_future")
            observed = read_clock["monotonic"] - age_ms / 1000
            previous = self._revisions.get(stream)
            if previous == (generation, sequence, digest):
                observed = self._stream_observed_at[stream]
            ttl = min(ttl, p["max_age_ms"])
            now = time.monotonic()
            if observed > now:
                raise ValueError("timestamp_in_future")
            if now > observed + ttl / 1000:
                raise ValueError("snapshot_stale")
            revision = (generation, sequence)
            if previous and (revision < previous[:2] or (revision == previous[:2] and digest != previous[2])):
                raise ValueError("revision_reused_or_regressed")

            output_kind = profile.output.kind
            entity_source_id = ""
            available = True
            scalar_value: float | None = None
            presence_bool: bool | None = None
            batch_instances: list[ObserverInstanceResult] = []
            single_x = single_y = single_conf = 0.0

            if output_kind == "scalar_measurement":
                raw_val = _field(data, p["value_path"])
                if type(raw_val) not in (int, float) or not math.isfinite(raw_val):
                    raise ValueError("scalar_measurement_invalid")
                scalar_value = float(raw_val)
                single_conf = float(_field(data, p["confidence_path"])) if p.get("confidence_path") else 1.0
                if type(single_conf) not in (int, float) or not math.isfinite(single_conf) or not 0 <= single_conf <= 1:
                    raise ValueError("scalar_confidence_invalid")
                entity_source_id = f"scalar:{p['value_path']}"
            elif output_kind == "presence_flag":
                raw_val = _field(data, p["value_path"])
                if type(raw_val) is not bool:
                    raise ValueError("presence_flag_must_be_boolean")
                presence_bool = raw_val
                single_conf = float(_field(data, p["confidence_path"])) if p.get("confidence_path") else 1.0
                if type(single_conf) not in (int, float) or not math.isfinite(single_conf) or not 0 <= single_conf <= 1:
                    raise ValueError("presence_confidence_invalid")
                entity_source_id = f"flag:{p['value_path']}"
            elif p.get("entities_path"):
                raw_list = _field(data, p["entities_path"])
                if not isinstance(raw_list, list):
                    raise ValueError("entities_list_required")
                max_entities = int(p.get("max_entities", 128))
                if len(raw_list) > max_entities:
                    raise ValueError("entity_list_exceeds_max_entities")
                seen_ids: set[str] = set()
                id_filter = p.get("source_entity_id", "")
                match_mode = p.get("source_identity_match", "exact")
                attr_paths = p.get("attributes_paths")
                for raw_item in raw_list:
                    if not isinstance(raw_item, Mapping):
                        raise ValueError("entity_item_must_be_object")
                    item_id = _field(raw_item, p["id_path"])
                    if not isinstance(item_id, str) or not item_id.strip():
                        raise ValueError("entity_identity_invalid")
                    if id_filter and not (item_id.startswith(id_filter) if match_mode == "prefix" else item_id == id_filter):
                        continue
                    if p.get("availability_path"):
                        item_avail = _field(raw_item, p["availability_path"])
                        if type(item_avail) is not bool:
                            raise ValueError("entity_availability_must_be_boolean")
                        if not item_avail:
                            continue
                    if item_id in seen_ids:
                        raise ValueError(f"duplicate_entity_id:{item_id}")
                    seen_ids.add(item_id)
                    ix, iy, iconf = (_field(raw_item, p[key]) for key in ("x_path", "y_path", "confidence_path"))
                    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (ix, iy, iconf)) or not 0 <= iconf <= 1:
                        raise ValueError("entity_measurement_invalid")
                    ibbox = _extract_bbox(raw_item, p, float(ix), float(iy))
                    ilabel = ""
                    if p.get("class_label_path"):
                        fl, rl = _optional_field(raw_item, p["class_label_path"])
                        if fl and rl is not None:
                            if not isinstance(rl, str) or len(rl) > 128:
                                raise ValueError("entity_class_label_invalid")
                            ilabel = rl.strip()
                    iattrs = _extract_attributes(raw_item, attr_paths)
                    batch_instances.append(ObserverInstanceResult(
                        instance_id=item_id,
                        point_x=float(ix),
                        point_y=float(iy),
                        bbox=ibbox,
                        match_count=1,
                        confidence=float(iconf),
                        reason="structured_state_observed",
                        class_label=ilabel,
                        attributes=iattrs,
                    ))
                entity_source_id = f"batch:{p['entities_path']}"
            else:
                entity = _field(data, p["entity_path"])
                entity_source_id = _field(entity, p["id_path"])
                if not isinstance(entity_source_id, str) or not (
                    entity_source_id.startswith(p['source_entity_id'])
                    if p.get('source_identity_match') == 'prefix'
                    else entity_source_id == p['source_entity_id']
                ):
                    raise ValueError("entity_identity_mismatch")
                if p.get('availability_path'):
                    available = _field(entity, p['availability_path'])
                    if type(available) is not bool:
                        raise ValueError('entity_availability_must_be_boolean')
                single_x, single_y, single_conf = (_field(entity, p[key]) for key in ("x_path", "y_path", "confidence_path"))
                if any(type(v) not in (int, float) or not math.isfinite(v) for v in (single_x, single_y, single_conf)) or not 0 <= single_conf <= 1:
                    raise ValueError("entity_measurement_invalid")
        except (KeyError, TypeError, ValueError) as exc:
            return reject("structured_state_invalid:" + str(exc))

        metadata = dict(origin_kind="external_provider", provider_kind="process_memory" if memory else "file_json",
            provider_id=p["provider_id"], provider_version=p["provider_version"],
            generation=generation, sequence=sequence, snapshot_sha256=digest,
            source_locator_sha256=hashlib.sha256(locator.encode()).hexdigest(),
            produced_at_unix_ms=produced_ms, observed_at_monotonic=observed,
            expires_at_monotonic=observed + ttl / 1000, entity_source_id=entity_source_id,
            coordinate_space=p["coordinate_space"], reader_provider_id=reader_id,
            invocation_purpose="READ_ONLY_EVIDENCE", input_authority=False,
            synchronized_with_capture=False)
        if frame is None:
            metadata.update(source_observation_id='structured_'+hashlib.sha256(repr((stream,generation,sequence)).encode()).hexdigest()[:24],
                window_hwnd=data['window_hwnd'], content_size=data.get('content_size',[]),
                coordinate_region=data.get('capture_region',[]),
                read_at_monotonic=response.structured_content['read_clock']['monotonic'])
        if reference:
            metadata["coordinate_reference"] = reference
        if memory:
            metadata['process']=dict(response.structured_content['process_provenance'])
        self._identities[consumer] = metadata
        self._identities[stream] = metadata
        self._stream_observed_at[stream] = observed
        self._revisions[stream] = (generation, sequence, digest)
        if not available:
            return reject('structured_state_target_unavailable')
        if self._consumed.get(consumer) == revision:
            return reject("structured_state_unchanged")
        self._consumed[consumer] = revision

        if output_kind == "scalar_measurement":
            return ObserverResult(
                True, profile.observer_id, profile.observer_type, profile.output,
                match_count=1, confidence=float(single_conf), scalar_value=scalar_value,
                sample_count=1, reason="structured_state_observed",
                source_metadata={"structured_state": metadata},
                observed_at_monotonic=observed, evidence_ttl_ms=ttl, coordinate_reference=reference,
            )
        if output_kind == "presence_flag":
            if presence_bool:
                return ObserverResult(
                    True, profile.observer_id, profile.observer_type, profile.output,
                    match_count=1, confidence=float(single_conf), reason="structured_state_observed",
                    source_metadata={"structured_state": metadata},
                    observed_at_monotonic=observed, evidence_ttl_ms=ttl, coordinate_reference=reference,
                )
            return ObserverResult(
                False, profile.observer_id, profile.observer_type, profile.output,
                match_count=0, confidence=0.0, reason="structured_state_flag_false",
                authoritative_negative=True, negative_confidence=float(single_conf),
                source_metadata={"structured_state": metadata},
                observed_at_monotonic=observed, evidence_ttl_ms=ttl, coordinate_reference=reference,
            )
        if p.get("entities_path"):
            if not batch_instances:
                return ObserverResult(
                    False, profile.observer_id, profile.observer_type, profile.output,
                    reason="structured_state_empty",
                    component_extraction_complete=bool(p.get("authoritative_absence_when_empty", False)),
                    authoritative_absence=bool(p.get("authoritative_absence_when_empty", False)),
                    source_metadata={"structured_state": metadata},
                    observed_at_monotonic=observed, evidence_ttl_ms=ttl, coordinate_reference=reference,
                )
            lead = batch_instances[0]
            return ObserverResult(
                True, profile.observer_id, profile.observer_type, profile.output,
                point_x=lead.point_x, point_y=lead.point_y, bbox=lead.bbox,
                match_count=len(batch_instances), aggregate_match_count=len(batch_instances),
                confidence=max(item.confidence for item in batch_instances),
                instances=tuple(batch_instances), reason="structured_state_observed",
                source_metadata={"structured_state": metadata},
                observed_at_monotonic=observed, evidence_ttl_ms=ttl, coordinate_reference=reference,
            )
        output = profile.output
        if p.get('source_identity_match') == 'prefix':
            output = replace(output, entity_id=output.entity_id + ':' + entity_source_id)
        return ObserverResult(True, profile.observer_id, profile.observer_type, output,
            point_x=float(single_x), point_y=float(single_y), confidence=float(single_conf), match_count=1,
            reason="structured_state_observed", source_metadata={"structured_state": metadata},
            observed_at_monotonic=observed, evidence_ttl_ms=ttl, coordinate_reference=reference)


def _respond_file_read(raw_request: bytes) -> bytes:
    """Existing ExternalIntegrationHost wire protocol; read-only, bounded file IO."""
    from automation_studio.external_integration import EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA, EXTERNAL_OPERATION_INVOKE
    request = json.loads(raw_request.decode("utf-8"))
    response = dict(schema=EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
        provider_id=request["provider_id"], adapter_id=request["adapter_id"],
        request_id=request["request_id"], operation=request["operation"], ok=False)
    try:
        if (request["operation"] != EXTERNAL_OPERATION_INVOKE or request["payload"]["capability_id"] != READ_CAPABILITY
                or request["payload"]["side_effect_class"] != "OBSERVE"):
            raise ValueError("read_operation_required")
        path = Path(request["payload"]["arguments"]["path"])
        with path.open("rb") as handle:
            raw = handle.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("snapshot_size_exceeded")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("snapshot_object_required")
        response.update(ok=True, result=dict(status="SUCCEEDED", structured_content=dict(
            snapshot=data, sha256=hashlib.sha256(raw).hexdigest(), read_clock=_snapshot_read_clock())))
    except (OSError, UnicodeError, ValueError, KeyError) as exc:
        response.update(error_code="STRUCTURED_STATE_FILE_READ_FAILED", detail=f"{type(exc).__name__}:{exc}")
    return json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _worker_main() -> None:
    if "--serve" in sys.argv[1:]:
        for request_line in sys.stdin.buffer:
            if request_line.strip():
                sys.stdout.buffer.write(_respond_file_read(request_line) + b"\n")
                sys.stdout.buffer.flush()
    else:
        sys.stdout.buffer.write(_respond_file_read(sys.stdin.buffer.read()))


if __name__ == "__main__":
    _worker_main()
