from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import math
import re
from typing import Any, Mapping, Sequence


STRUCTURED_DATA_RUNTIME_SCHEMA = "structured_data_runtime_v0_1"
STRUCTURED_DATA_RUNTIME_CONTRACT = (
    "generic_json_compatible_object_collection_ops_bounded_no_eval_no_io_v0_1"
)

STRUCTURED_DATA_OPS = frozenset(
    {
        "data_object_get",
        "data_object_set",
        "data_parse_scalar",
        "data_collection_info",
        "data_collection_get",
        "data_collection_associate_nearest",
        "data_collection_find",
        "data_collection_filter",
        "data_collection_quantifier",
        "data_collection_project",
        "data_collection_transform_records",
    }
)

DATA_OBJECT_TYPE_REQUIRED = "DATA_OBJECT_TYPE_REQUIRED"
DATA_OBJECT_KEY_INVALID = "DATA_OBJECT_KEY_INVALID"
DATA_OBJECT_VALUE_REQUIRED = "DATA_OBJECT_VALUE_REQUIRED"
DATA_OBJECT_DUPLICATE_KEY = "DATA_OBJECT_DUPLICATE_KEY"
DATA_OBJECT_DUPLICATE_POLICY_UNSUPPORTED = "DATA_OBJECT_DUPLICATE_POLICY_UNSUPPORTED"
DATA_OBJECT_FIELD_LIMIT_EXCEEDED = "DATA_OBJECT_FIELD_LIMIT_EXCEEDED"
DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE = "DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE"
DATA_OBJECT_VALUE_LIMIT_EXCEEDED = "DATA_OBJECT_VALUE_LIMIT_EXCEEDED"
DATA_SCALAR_TYPE_REQUIRED = "DATA_SCALAR_TYPE_REQUIRED"
DATA_PARSE_MODE_UNSUPPORTED = "DATA_PARSE_MODE_UNSUPPORTED"
DATA_PARSE_EMPTY = "DATA_PARSE_EMPTY"
DATA_PARSE_INVALID = "DATA_PARSE_INVALID"
DATA_PARSE_DEFAULT_INVALID = "DATA_PARSE_DEFAULT_INVALID"
DATA_PARSE_TEXT_TOO_LONG = "DATA_PARSE_TEXT_TOO_LONG"
DATA_COLLECTION_TYPE_REQUIRED = "DATA_COLLECTION_TYPE_REQUIRED"
DATA_PATH_INVALID = "DATA_PATH_INVALID"
DATA_PATH_NOT_FOUND = "DATA_PATH_NOT_FOUND"
DATA_COLLECTION_INDEX_INVALID = "DATA_COLLECTION_INDEX_INVALID"
DATA_COLLECTION_INDEX_OUT_OF_BOUNDS = "DATA_COLLECTION_INDEX_OUT_OF_BOUNDS"
DATA_COLLECTION_SCAN_LIMIT_EXCEEDED = "DATA_COLLECTION_SCAN_LIMIT_EXCEEDED"
DATA_COLLECTION_RESULT_LIMIT_EXCEEDED = "DATA_COLLECTION_RESULT_LIMIT_EXCEEDED"
DATA_ASSOCIATION_METRIC_UNSUPPORTED = "DATA_ASSOCIATION_METRIC_UNSUPPORTED"
DATA_ASSOCIATION_COORDINATE_INVALID = "DATA_ASSOCIATION_COORDINATE_INVALID"
DATA_ASSOCIATION_DISTANCE_INVALID = "DATA_ASSOCIATION_DISTANCE_INVALID"
DATA_ASSOCIATION_NO_MATCH = "DATA_ASSOCIATION_NO_MATCH"
DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED = "DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED"
DATA_PREDICATE_OPERATOR_UNSUPPORTED = "DATA_PREDICATE_OPERATOR_UNSUPPORTED"
DATA_PREDICATE_TYPE_UNSUPPORTED = "DATA_PREDICATE_TYPE_UNSUPPORTED"
DATA_QUANTIFIER_MODE_UNSUPPORTED = "DATA_QUANTIFIER_MODE_UNSUPPORTED"
DATA_COLLECTION_TRANSFORM_RULES_REQUIRED = "DATA_COLLECTION_TRANSFORM_RULES_REQUIRED"
DATA_COLLECTION_TRANSFORM_RULE_INVALID = "DATA_COLLECTION_TRANSFORM_RULE_INVALID"
DATA_COLLECTION_TRANSFORM_DUPLICATE_KEY = "DATA_COLLECTION_TRANSFORM_DUPLICATE_KEY"
DATA_COLLECTION_TRANSFORM_POLICY_UNSUPPORTED = "DATA_COLLECTION_TRANSFORM_POLICY_UNSUPPORTED"

MAX_STRUCTURED_DATA_SCAN_LIMIT = 10000
MAX_STRUCTURED_DATA_RESULT_LIMIT = 10000
MAX_STRUCTURED_DATA_TEXT_LENGTH = 100000
MAX_STRUCTURED_DATA_OBJECT_FIELDS = 1024
MAX_STRUCTURED_DATA_JSON_DEPTH = 32
MAX_STRUCTURED_DATA_JSON_NODES = 10000
MAX_STRUCTURED_DATA_ASSOCIATION_COMPARISONS = 1000000

_INTEGER_TEXT_PATTERN = r"^[+-]?\d+$"
_FLOAT_TEXT_PATTERN = r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"


@dataclass(frozen=True)
class StructuredDataExecutionResult:
    ok: bool
    outputs: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": STRUCTURED_DATA_RUNTIME_SCHEMA,
            "contract": STRUCTURED_DATA_RUNTIME_CONTRACT,
            "ok": bool(self.ok),
            "outputs": deepcopy(self.outputs),
            "error_code": str(self.error_code or ""),
            "detail": str(self.detail or ""),
        }


class StructuredDataRuntimeError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code or "STRUCTURED_DATA_RUNTIME_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}")


def _success(**outputs: Any) -> StructuredDataExecutionResult:
    payload = {
        "ok": True,
        "error_code": "",
        "detail": "",
        **deepcopy(outputs),
    }
    return StructuredDataExecutionResult(True, payload)


def _failure(code: str, detail: str, **outputs: Any) -> StructuredDataExecutionResult:
    payload = {
        "ok": False,
        "error_code": str(code),
        "detail": str(detail),
        **deepcopy(outputs),
    }
    return StructuredDataExecutionResult(False, payload, str(code), str(detail))


def _path_segments(path: Any) -> tuple[str, ...]:
    text = str(path or "").strip()
    if not text or text == "$":
        return ()
    if text.startswith("$."):
        text = text[2:]
    segments = tuple(part.strip() for part in text.split("."))
    if not segments or any(not part for part in segments):
        raise StructuredDataRuntimeError(
            DATA_PATH_INVALID,
            f"field path must be dot-separated non-empty segments, got {path!r}",
        )
    return segments


def resolve_structured_path(value: Any, path: Any) -> tuple[bool, Any]:
    current = value
    for segment in _path_segments(path):
        if isinstance(current, Mapping):
            if segment not in current:
                return False, None
            current = current[segment]
            continue
        if isinstance(current, (list, tuple)):
            try:
                index = int(segment)
            except Exception:
                return False, None
            if index < 0 or index >= len(current):
                return False, None
            current = current[index]
            continue
        return False, None
    return True, deepcopy(current)


def _json_compatible_copy(
    value: Any,
    *,
    max_depth: int = MAX_STRUCTURED_DATA_JSON_DEPTH,
    max_nodes: int = MAX_STRUCTURED_DATA_JSON_NODES,
) -> Any:
    """Return a bounded deep copy containing only JSON-compatible primitives."""

    visited_nodes = 0
    active_containers: set[int] = set()

    def _walk(item: Any, depth: int) -> Any:
        nonlocal visited_nodes
        visited_nodes += 1
        if visited_nodes > max_nodes:
            raise StructuredDataRuntimeError(
                DATA_OBJECT_VALUE_LIMIT_EXCEEDED,
                f"JSON-compatible value exceeds max_nodes={max_nodes}",
            )
        if depth > max_depth:
            raise StructuredDataRuntimeError(
                DATA_OBJECT_VALUE_LIMIT_EXCEEDED,
                f"JSON-compatible value exceeds max_depth={max_depth}",
            )

        if item is None or isinstance(item, (bool, int, str)):
            if isinstance(item, str) and len(item) > MAX_STRUCTURED_DATA_TEXT_LENGTH:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_VALUE_LIMIT_EXCEEDED,
                    f"string length={len(item)} exceeds max={MAX_STRUCTURED_DATA_TEXT_LENGTH}",
                )
            return item

        if isinstance(item, float):
            if not math.isfinite(item):
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE,
                    "non-finite float is not JSON-compatible",
                )
            return float(item)

        if isinstance(item, Mapping):
            identity = id(item)
            if identity in active_containers:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE,
                    "cyclic object value is not JSON-compatible",
                )
            active_containers.add(identity)
            try:
                result: dict[str, Any] = {}
                for raw_key, raw_value in item.items():
                    if not isinstance(raw_key, str):
                        raise StructuredDataRuntimeError(
                            DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE,
                            f"object key must be string, got {type(raw_key).__name__}",
                        )
                    if len(raw_key) > 256:
                        raise StructuredDataRuntimeError(
                            DATA_OBJECT_VALUE_LIMIT_EXCEEDED,
                            f"object key length={len(raw_key)} exceeds max=256",
                        )
                    result[raw_key] = _walk(raw_value, depth + 1)
                return result
            finally:
                active_containers.remove(identity)

        if isinstance(item, list):
            identity = id(item)
            if identity in active_containers:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE,
                    "cyclic list value is not JSON-compatible",
                )
            active_containers.add(identity)
            try:
                return [_walk(child, depth + 1) for child in item]
            finally:
                active_containers.remove(identity)

        raise StructuredDataRuntimeError(
            DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE,
            f"value type {type(item).__name__} is not JSON-compatible",
        )

    return _walk(value, 0)


def _object_field_limit(params: Mapping[str, Any]) -> int:
    try:
        limit = int(params.get("max_fields", 64) or 64)
    except Exception as exc:
        raise StructuredDataRuntimeError(
            DATA_OBJECT_FIELD_LIMIT_EXCEEDED,
            f"max_fields must be an integer: {type(exc).__name__}: {exc}",
        ) from exc
    return max(1, min(MAX_STRUCTURED_DATA_OBJECT_FIELDS, limit))


def _parse_scalar_value(
    value: Any,
    *,
    target_type: str,
    trim_whitespace: bool,
    max_chars: int,
) -> Any:
    mode = str(target_type or "string").strip().lower()
    if mode not in {"string", "integer", "float", "boolean"}:
        raise StructuredDataRuntimeError(
            DATA_PARSE_MODE_UNSUPPORTED,
            f"target_type must be string/integer/float/boolean, got {target_type!r}",
        )

    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        raise StructuredDataRuntimeError(
            DATA_SCALAR_TYPE_REQUIRED,
            f"expected scalar input, got {type(value).__name__}",
        )

    if value is None:
        raise StructuredDataRuntimeError(
            DATA_PARSE_EMPTY,
            "input value is null/empty",
        )

    if isinstance(value, str):
        text = value.strip() if trim_whitespace else value
        if len(text) > max_chars:
            raise StructuredDataRuntimeError(
                DATA_PARSE_TEXT_TOO_LONG,
                f"text length={len(text)} exceeds max_chars={max_chars}",
            )
        if text == "":
            raise StructuredDataRuntimeError(
                DATA_PARSE_EMPTY,
                "input text is empty",
            )
    else:
        text = ""

    if mode == "string":
        if isinstance(value, str):
            return text
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if not math.isfinite(value):
                raise StructuredDataRuntimeError(
                    DATA_PARSE_INVALID,
                    "non-finite float cannot be converted to string",
                )
            return repr(value)
        raise StructuredDataRuntimeError(
            DATA_SCALAR_TYPE_REQUIRED,
            f"unsupported scalar type={type(value).__name__}",
        )

    if mode == "integer":
        if isinstance(value, bool):
            raise StructuredDataRuntimeError(
                DATA_PARSE_INVALID,
                "boolean input is not an integer parse source",
            )
        if isinstance(value, int):
            return int(value)
        if isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer():
                raise StructuredDataRuntimeError(
                    DATA_PARSE_INVALID,
                    f"float {value!r} is not a finite integer value",
                )
            return int(value)
        if isinstance(value, str) and re.fullmatch(_INTEGER_TEXT_PATTERN, text):
            try:
                return int(text, 10)
            except (TypeError, ValueError, OverflowError) as exc:
                raise StructuredDataRuntimeError(
                    DATA_PARSE_INVALID,
                    f"integer text could not be represented: {type(exc).__name__}: {exc}",
                ) from exc
        raise StructuredDataRuntimeError(
            DATA_PARSE_INVALID,
            f"value {value!r} is not a base-10 integer",
        )

    if mode == "float":
        if isinstance(value, bool):
            raise StructuredDataRuntimeError(
                DATA_PARSE_INVALID,
                "boolean input is not a float parse source",
            )
        if isinstance(value, (int, float)):
            parsed = float(value)
        elif isinstance(value, str) and re.fullmatch(_FLOAT_TEXT_PATTERN, text):
            parsed = float(text)
        else:
            raise StructuredDataRuntimeError(
                DATA_PARSE_INVALID,
                f"value {value!r} is not a locale-neutral float",
            )
        if not math.isfinite(parsed):
            raise StructuredDataRuntimeError(
                DATA_PARSE_INVALID,
                "non-finite float is not allowed",
            )
        return parsed

    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, str):
        normalized = text.casefold()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    raise StructuredDataRuntimeError(
        DATA_PARSE_INVALID,
        f"value {value!r} is not boolean true/false",
    )


def _parse_default_scalar(
    params: Mapping[str, Any],
    *,
    target_type: str,
    trim_whitespace: bool,
    max_chars: int,
) -> Any:
    try:
        return _parse_scalar_value(
            deepcopy(params.get("default_value")),
            target_type=target_type,
            trim_whitespace=trim_whitespace,
            max_chars=max_chars,
        )
    except StructuredDataRuntimeError as exc:
        raise StructuredDataRuntimeError(
            DATA_PARSE_DEFAULT_INVALID,
            f"default_value is invalid for target_type={target_type}: {exc.code}: {exc.detail}",
        ) from exc


def _collection(value: Any) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        raise StructuredDataRuntimeError(
            DATA_COLLECTION_TYPE_REQUIRED,
            f"expected list/tuple, got {type(value).__name__}",
        )
    return list(value)


def _scan_limit(params: Mapping[str, Any]) -> int:
    try:
        limit = int(params.get("max_scan", 256) or 256)
    except Exception as exc:
        raise StructuredDataRuntimeError(
            DATA_COLLECTION_SCAN_LIMIT_EXCEEDED,
            f"max_scan must be an integer: {type(exc).__name__}: {exc}",
        ) from exc
    return max(1, min(MAX_STRUCTURED_DATA_SCAN_LIMIT, limit))


def _result_limit(params: Mapping[str, Any]) -> int:
    try:
        limit = int(params.get("max_results", 256) or 256)
    except Exception as exc:
        raise StructuredDataRuntimeError(
            DATA_COLLECTION_RESULT_LIMIT_EXCEEDED,
            f"max_results must be an integer: {type(exc).__name__}: {exc}",
        ) from exc
    return max(1, min(MAX_STRUCTURED_DATA_RESULT_LIMIT, limit))


def _require_scan_bound(items: Sequence[Any], params: Mapping[str, Any]) -> int:
    limit = _scan_limit(params)
    if len(items) > limit:
        raise StructuredDataRuntimeError(
            DATA_COLLECTION_SCAN_LIMIT_EXCEEDED,
            f"collection length={len(items)} exceeds max_scan={limit}",
        )
    return limit


def _association_coordinate(item: Any, path: Any, *, side: str, axis: str) -> float:
    found, raw = resolve_structured_path(item, path)
    if not found or isinstance(raw, bool):
        raise StructuredDataRuntimeError(
            DATA_ASSOCIATION_COORDINATE_INVALID,
            f"{side} {axis} coordinate path {path!r} is missing or non-numeric",
        )
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise StructuredDataRuntimeError(
            DATA_ASSOCIATION_COORDINATE_INVALID,
            f"{side} {axis} coordinate at {path!r} is not numeric: {raw!r}",
        ) from exc
    if not math.isfinite(value):
        raise StructuredDataRuntimeError(
            DATA_ASSOCIATION_COORDINATE_INVALID,
            f"{side} {axis} coordinate at {path!r} is not finite",
        )
    return value


def _association_distance(
    anchor: Any,
    candidate: Any,
    *,
    metric: str,
    anchor_x_path: Any,
    anchor_y_path: Any,
    candidate_x_path: Any,
    candidate_y_path: Any,
) -> float:
    if metric == "absolute_y":
        ay = _association_coordinate(anchor, anchor_y_path, side="anchor", axis="y")
        cy = _association_coordinate(candidate, candidate_y_path, side="candidate", axis="y")
        return abs(ay - cy)
    if metric == "absolute_x":
        ax = _association_coordinate(anchor, anchor_x_path, side="anchor", axis="x")
        cx = _association_coordinate(candidate, candidate_x_path, side="candidate", axis="x")
        return abs(ax - cx)
    if metric == "euclidean":
        ax = _association_coordinate(anchor, anchor_x_path, side="anchor", axis="x")
        ay = _association_coordinate(anchor, anchor_y_path, side="anchor", axis="y")
        cx = _association_coordinate(candidate, candidate_x_path, side="candidate", axis="x")
        cy = _association_coordinate(candidate, candidate_y_path, side="candidate", axis="y")
        return math.hypot(ax - cx, ay - cy)
    raise StructuredDataRuntimeError(
        DATA_ASSOCIATION_METRIC_UNSUPPORTED,
        f"metric must be absolute_y/absolute_x/euclidean, got {metric!r}",
    )


def _contains(container: Any, expected: Any) -> bool:
    if isinstance(container, str):
        return str(expected) in container
    if isinstance(container, (list, tuple, set, frozenset)):
        return expected in container
    if isinstance(container, Mapping):
        return expected in container
    raise StructuredDataRuntimeError(
        DATA_PREDICATE_TYPE_UNSUPPORTED,
        f"contains requires string/list/object, got {type(container).__name__}",
    )


def _predicate(
    item: Any,
    *,
    field_path: Any,
    operator: Any,
    expected: Any,
) -> bool:
    op = str(operator or "equals").strip().lower()
    found, actual = resolve_structured_path(item, field_path)

    if op == "exists":
        return bool(found)
    if op == "not_exists":
        return not bool(found)
    if not found:
        # Missing fields never satisfy value predicates, including not-equals.
        return False

    if op in {"equals", "eq", "=="}:
        return actual == expected
    if op in {"not_equals", "ne", "!="}:
        return actual != expected
    if op == "contains":
        return _contains(actual, expected)
    if op == "not_contains":
        return not _contains(actual, expected)
    if op in {"gt", ">"}:
        try:
            return actual > expected
        except TypeError as exc:
            raise StructuredDataRuntimeError(
                DATA_PREDICATE_TYPE_UNSUPPORTED,
                f"cannot compare {type(actual).__name__} > {type(expected).__name__}",
            ) from exc
    if op in {"gte", ">="}:
        try:
            return actual >= expected
        except TypeError as exc:
            raise StructuredDataRuntimeError(
                DATA_PREDICATE_TYPE_UNSUPPORTED,
                f"cannot compare {type(actual).__name__} >= {type(expected).__name__}",
            ) from exc
    if op in {"lt", "<"}:
        try:
            return actual < expected
        except TypeError as exc:
            raise StructuredDataRuntimeError(
                DATA_PREDICATE_TYPE_UNSUPPORTED,
                f"cannot compare {type(actual).__name__} < {type(expected).__name__}",
            ) from exc
    if op in {"lte", "<="}:
        try:
            return actual <= expected
        except TypeError as exc:
            raise StructuredDataRuntimeError(
                DATA_PREDICATE_TYPE_UNSUPPORTED,
                f"cannot compare {type(actual).__name__} <= {type(expected).__name__}",
            ) from exc

    raise StructuredDataRuntimeError(
        DATA_PREDICATE_OPERATOR_UNSUPPORTED,
        f"unsupported predicate operator={operator!r}",
    )


def execute_structured_data_operation(
    op: str,
    *,
    value: Any,
    params: Mapping[str, Any] | None = None,
    index_value: Any = None,
    expected_value: Any = None,
    expected_is_bound: bool = False,
    object_is_bound: bool = False,
    field_value: Any = None,
    field_value_is_bound: bool = False,
    secondary_value: Any = None,
    secondary_is_bound: bool = False,
) -> StructuredDataExecutionResult:
    """Execute one generic structured-data primitive.

    The function is intentionally pure: no eval/exec, filesystem, network,
    capture, input, scheduler or Runner authority.
    """

    params = dict(params or {})
    try:
        if op == "data_object_set":
            raw_key = params.get("key", "")
            if not isinstance(raw_key, str):
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_KEY_INVALID,
                    f"key must be a string, got {type(raw_key).__name__}",
                )
            key = raw_key
            if (
                not key
                or key.strip() != key
                or "." in key
                or len(key) > 256
            ):
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_KEY_INVALID,
                    "key must be one non-empty exact field name without leading/trailing whitespace or dot-path syntax",
                )
            if not field_value_is_bound:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_VALUE_REQUIRED,
                    "data_object_set requires one runtime value binding",
                )

            if object_is_bound:
                if not isinstance(value, Mapping):
                    raise StructuredDataRuntimeError(
                        DATA_OBJECT_TYPE_REQUIRED,
                        f"bound object input must be a mapping, got {type(value).__name__}",
                    )
                result_object = _json_compatible_copy(value)
            elif value is None:
                result_object = {}
            elif isinstance(value, Mapping):
                # Direct runtime/unit use may provide a base object without an
                # explicit binding flag; the canonical Runner passes the flag.
                result_object = _json_compatible_copy(value)
            else:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_TYPE_REQUIRED,
                    f"object input must be a mapping, got {type(value).__name__}",
                )

            max_fields = _object_field_limit(params)
            duplicate_policy = str(
                params.get("duplicate_policy", "failure") or "failure"
            ).strip().lower()
            if duplicate_policy not in {"failure", "overwrite", "keep_existing"}:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_DUPLICATE_POLICY_UNSUPPORTED,
                    f"duplicate_policy must be failure/overwrite/keep_existing, got {duplicate_policy!r}",
                )

            if len(result_object) > max_fields:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_FIELD_LIMIT_EXCEEDED,
                    f"existing object field count={len(result_object)} exceeds max_fields={max_fields}",
                )

            existed = key in result_object
            if existed and duplicate_policy == "failure":
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_DUPLICATE_KEY,
                    f"field {key!r} already exists",
                )
            if existed and duplicate_policy == "keep_existing":
                return _success(
                    result=result_object,
                    object=result_object,
                    field_count=len(result_object),
                    key=key,
                    replaced=False,
                    kept_existing=True,
                )

            copied_value = _json_compatible_copy(field_value)
            if not existed and len(result_object) + 1 > max_fields:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_FIELD_LIMIT_EXCEEDED,
                    f"object field count would exceed max_fields={max_fields}",
                )
            result_object[key] = copied_value
            return _success(
                result=result_object,
                object=result_object,
                field_count=len(result_object),
                key=key,
                replaced=bool(existed),
                kept_existing=False,
            )

        if op == "data_parse_scalar":
            target_type = str(params.get("target_type", "string") or "string").strip().lower()
            trim_whitespace = bool(params.get("trim_whitespace", True))
            try:
                max_chars = int(params.get("max_chars", 4096) or 4096)
            except Exception as exc:
                raise StructuredDataRuntimeError(
                    DATA_PARSE_TEXT_TOO_LONG,
                    f"max_chars must be an integer: {type(exc).__name__}: {exc}",
                ) from exc
            max_chars = max(1, min(MAX_STRUCTURED_DATA_TEXT_LENGTH, max_chars))

            try:
                parsed = _parse_scalar_value(
                    value,
                    target_type=target_type,
                    trim_whitespace=trim_whitespace,
                    max_chars=max_chars,
                )
                return _success(
                    result=parsed,
                    value=parsed,
                    parsed_type=target_type,
                    used_default=False,
                    source_type=type(value).__name__,
                )
            except StructuredDataRuntimeError as exc:
                if exc.code == DATA_PARSE_EMPTY:
                    policy_name = "empty_policy"
                    fallback_reason = "empty"
                elif exc.code == DATA_PARSE_INVALID:
                    policy_name = "invalid_policy"
                    fallback_reason = "invalid"
                else:
                    # Bounds, unsupported modes and non-scalar inputs fail closed;
                    # saved default policy must not mask an architecture/type error.
                    raise
                policy = str(params.get(policy_name, "failure") or "failure").strip().lower()
                if policy == "default":
                    default = _parse_default_scalar(
                        params,
                        target_type=target_type,
                        trim_whitespace=trim_whitespace,
                        max_chars=max_chars,
                    )
                    return _success(
                        result=default,
                        value=default,
                        parsed_type=target_type,
                        used_default=True,
                        source_type=type(value).__name__,
                        fallback_reason=fallback_reason,
                    )
                if policy != "failure":
                    raise StructuredDataRuntimeError(
                        DATA_PARSE_MODE_UNSUPPORTED,
                        f"{policy_name} must be failure/default, got {policy!r}",
                    )
                raise

        if op == "data_object_get":
            if not isinstance(value, (Mapping, list, tuple)):
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_TYPE_REQUIRED,
                    f"expected object/list root, got {type(value).__name__}",
                )
            path = params.get("path", "")
            found, selected = resolve_structured_path(value, path)
            if found:
                return _success(
                    result=selected,
                    value=selected,
                    found=True,
                    path=str(path or ""),
                )
            missing_policy = str(params.get("missing_policy", "failure") or "failure")
            if missing_policy == "default":
                default = deepcopy(params.get("default_value"))
                return _success(
                    result=default,
                    value=default,
                    found=False,
                    path=str(path or ""),
                    used_default=True,
                )
            raise StructuredDataRuntimeError(
                DATA_PATH_NOT_FOUND,
                f"path {path!r} was not found",
            )

        if op == "data_collection_associate_nearest":
            anchors = _collection(value)
            if not secondary_is_bound:
                raise StructuredDataRuntimeError(
                    DATA_COLLECTION_TYPE_REQUIRED,
                    "data_collection_associate_nearest requires a candidates collection binding",
                )
            candidates = _collection(secondary_value)
            _require_scan_bound(anchors, params)
            _require_scan_bound(candidates, params)

            metric = str(params.get("metric", "absolute_y") or "absolute_y").strip().lower()
            if metric not in {"absolute_y", "absolute_x", "euclidean"}:
                raise StructuredDataRuntimeError(
                    DATA_ASSOCIATION_METRIC_UNSUPPORTED,
                    f"metric must be absolute_y/absolute_x/euclidean, got {metric!r}",
                )
            try:
                max_distance = float(params.get("max_distance", 64.0))
            except (TypeError, ValueError, OverflowError) as exc:
                raise StructuredDataRuntimeError(
                    DATA_ASSOCIATION_DISTANCE_INVALID,
                    f"max_distance must be numeric: {type(exc).__name__}: {exc}",
                ) from exc
            if not math.isfinite(max_distance) or max_distance < 0.0:
                raise StructuredDataRuntimeError(
                    DATA_ASSOCIATION_DISTANCE_INVALID,
                    f"max_distance must be finite and >= 0, got {max_distance!r}",
                )
            try:
                max_comparisons = int(params.get("max_comparisons", 65536) or 65536)
            except Exception as exc:
                raise StructuredDataRuntimeError(
                    DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED,
                    f"max_comparisons must be an integer: {type(exc).__name__}: {exc}",
                ) from exc
            max_comparisons = max(
                1,
                min(MAX_STRUCTURED_DATA_ASSOCIATION_COMPARISONS, max_comparisons),
            )
            max_results = _result_limit(params)
            unmatched_policy = str(
                params.get("unmatched_policy", "failure") or "failure"
            ).strip().lower()
            if unmatched_policy not in {"failure", "skip"}:
                raise StructuredDataRuntimeError(
                    DATA_ASSOCIATION_NO_MATCH,
                    f"unmatched_policy must be failure/skip, got {unmatched_policy!r}",
                )
            reuse_candidates = bool(params.get("reuse_candidates", False))
            anchor_x_path = params.get("anchor_x_path", "box.x")
            anchor_y_path = params.get("anchor_y_path", "box.y")
            candidate_x_path = params.get("candidate_x_path", "box.x")
            candidate_y_path = params.get("candidate_y_path", "box.y")

            pairs: list[dict[str, Any]] = []
            used_candidate_indexes: set[int] = set()
            unmatched_anchor_indexes: list[int] = []
            comparisons = 0

            for anchor_index, anchor in enumerate(anchors):
                best_index = -1
                best_distance = float("inf")
                for candidate_index, candidate in enumerate(candidates):
                    if not reuse_candidates and candidate_index in used_candidate_indexes:
                        continue
                    comparisons += 1
                    if comparisons > max_comparisons:
                        raise StructuredDataRuntimeError(
                            DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED,
                            f"association comparisons exceed max_comparisons={max_comparisons}",
                        )
                    distance = _association_distance(
                        anchor,
                        candidate,
                        metric=metric,
                        anchor_x_path=anchor_x_path,
                        anchor_y_path=anchor_y_path,
                        candidate_x_path=candidate_x_path,
                        candidate_y_path=candidate_y_path,
                    )
                    if distance < best_distance:
                        best_distance = distance
                        best_index = candidate_index

                if best_index < 0 or best_distance > max_distance:
                    unmatched_anchor_indexes.append(anchor_index)
                    if unmatched_policy == "failure":
                        raise StructuredDataRuntimeError(
                            DATA_ASSOCIATION_NO_MATCH,
                            f"anchor index={anchor_index} has no candidate within max_distance={max_distance}",
                        )
                    continue

                if len(pairs) >= max_results:
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_RESULT_LIMIT_EXCEEDED,
                        f"association results exceed max_results={max_results}",
                    )

                if not reuse_candidates:
                    used_candidate_indexes.add(best_index)
                pairs.append(
                    {
                        "anchor": _json_compatible_copy(anchor),
                        "candidate": _json_compatible_copy(candidates[best_index]),
                        "anchor_index": anchor_index,
                        "candidate_index": best_index,
                        "distance": float(best_distance),
                        "metric": metric,
                    }
                )

            return _success(
                result=pairs,
                pairs=pairs,
                count=len(pairs),
                anchor_count=len(anchors),
                candidate_count=len(candidates),
                unmatched_count=len(unmatched_anchor_indexes),
                unmatched_anchor_indexes=unmatched_anchor_indexes,
                comparisons=comparisons,
                metric=metric,
                reused_candidates=reuse_candidates,
            )

        if op == "data_collection_transform_records":
            items = _collection(value)
            _require_scan_bound(items, params)
            max_results = _result_limit(params)
            max_fields = _object_field_limit(params)
            raw_rules = params.get("field_rules", [])
            if not isinstance(raw_rules, list) or not raw_rules:
                raise StructuredDataRuntimeError(
                    DATA_COLLECTION_TRANSFORM_RULES_REQUIRED,
                    "field_rules must be one non-empty JSON list of declarative field mappings",
                )
            if len(raw_rules) > max_fields:
                raise StructuredDataRuntimeError(
                    DATA_OBJECT_FIELD_LIMIT_EXCEEDED,
                    f"field_rules count={len(raw_rules)} exceeds max_fields={max_fields}",
                )

            default_missing_policy = str(
                params.get("missing_policy", "failure") or "failure"
            ).strip().lower()
            default_invalid_policy = str(
                params.get("invalid_policy", "failure") or "failure"
            ).strip().lower()
            allowed_policies = {"failure", "skip_record", "default"}
            if default_missing_policy not in allowed_policies:
                raise StructuredDataRuntimeError(
                    DATA_COLLECTION_TRANSFORM_POLICY_UNSUPPORTED,
                    f"missing_policy must be failure/skip_record/default, got {default_missing_policy!r}",
                )
            if default_invalid_policy not in allowed_policies:
                raise StructuredDataRuntimeError(
                    DATA_COLLECTION_TRANSFORM_POLICY_UNSUPPORTED,
                    f"invalid_policy must be failure/skip_record/default, got {default_invalid_policy!r}",
                )
            try:
                max_chars = int(params.get("max_chars", 4096) or 4096)
            except Exception as exc:
                raise StructuredDataRuntimeError(
                    DATA_PARSE_TEXT_TOO_LONG,
                    f"max_chars must be an integer: {type(exc).__name__}: {exc}",
                ) from exc
            max_chars = max(1, min(MAX_STRUCTURED_DATA_TEXT_LENGTH, max_chars))

            normalized_rules: list[dict[str, Any]] = []
            seen_keys: set[str] = set()
            for rule_index, raw_rule in enumerate(raw_rules):
                if not isinstance(raw_rule, Mapping):
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_TRANSFORM_RULE_INVALID,
                        f"field_rules[{rule_index}] must be an object",
                    )
                key = raw_rule.get("key")
                if (
                    not isinstance(key, str)
                    or not key
                    or key.strip() != key
                    or "." in key
                    or len(key) > 256
                ):
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_TRANSFORM_RULE_INVALID,
                        f"field_rules[{rule_index}].key must be one exact non-empty field name",
                    )
                if key in seen_keys:
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_TRANSFORM_DUPLICATE_KEY,
                        f"field_rules[{rule_index}] duplicates output key {key!r}",
                    )
                seen_keys.add(key)
                transform = str(raw_rule.get("transform", "copy") or "copy").strip().lower()
                if transform not in {"copy", "string", "integer", "float", "boolean"}:
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_TRANSFORM_RULE_INVALID,
                        f"field_rules[{rule_index}].transform unsupported: {transform!r}",
                    )
                missing_policy = str(
                    raw_rule.get("missing_policy", default_missing_policy)
                    or default_missing_policy
                ).strip().lower()
                invalid_policy = str(
                    raw_rule.get("invalid_policy", default_invalid_policy)
                    or default_invalid_policy
                ).strip().lower()
                if missing_policy not in allowed_policies or invalid_policy not in allowed_policies:
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_TRANSFORM_POLICY_UNSUPPORTED,
                        f"field_rules[{rule_index}] policies must be failure/skip_record/default",
                    )
                normalized_rules.append({
                    "key": key,
                    "path": str(raw_rule.get("path", "") or ""),
                    "transform": transform,
                    "missing_policy": missing_policy,
                    "invalid_policy": invalid_policy,
                    "default_value": deepcopy(raw_rule.get("default_value")),
                    "trim_whitespace": bool(raw_rule.get("trim_whitespace", True)),
                })

            records: list[dict[str, Any]] = []
            skipped = 0
            for item_index, item in enumerate(items):
                record: dict[str, Any] = {}
                skip_record = False
                for rule in normalized_rules:
                    key = str(rule["key"])
                    path = str(rule["path"])
                    found, selected = resolve_structured_path(item, path)
                    if not found:
                        policy = str(rule["missing_policy"])
                        if policy == "skip_record":
                            skip_record = True
                            break
                        if policy == "default":
                            selected = deepcopy(rule["default_value"])
                        else:
                            raise StructuredDataRuntimeError(
                                DATA_PATH_NOT_FOUND,
                                f"item[{item_index}] field {key!r} path {path!r} not found",
                            )

                    transform = str(rule["transform"])
                    if transform == "copy":
                        transformed = _json_compatible_copy(selected)
                    else:
                        try:
                            transformed = _parse_scalar_value(
                                selected,
                                target_type=transform,
                                trim_whitespace=bool(rule["trim_whitespace"]),
                                max_chars=max_chars,
                            )
                        except StructuredDataRuntimeError as exc:
                            if exc.code not in {DATA_PARSE_EMPTY, DATA_PARSE_INVALID}:
                                raise
                            policy = str(rule["invalid_policy"])
                            if policy == "skip_record":
                                skip_record = True
                                break
                            if policy == "default":
                                try:
                                    transformed = _parse_scalar_value(
                                        deepcopy(rule["default_value"]),
                                        target_type=transform,
                                        trim_whitespace=bool(rule["trim_whitespace"]),
                                        max_chars=max_chars,
                                    )
                                except StructuredDataRuntimeError as default_exc:
                                    raise StructuredDataRuntimeError(
                                        DATA_PARSE_DEFAULT_INVALID,
                                        f"item[{item_index}] field {key!r} default invalid: "
                                        f"{default_exc.code}: {default_exc.detail}",
                                    ) from default_exc
                            else:
                                raise StructuredDataRuntimeError(
                                    exc.code,
                                    f"item[{item_index}] field {key!r}: {exc.detail}",
                                ) from exc
                    record[key] = transformed

                if skip_record:
                    skipped += 1
                    continue
                records.append(record)
                if len(records) > max_results:
                    raise StructuredDataRuntimeError(
                        DATA_COLLECTION_RESULT_LIMIT_EXCEEDED,
                        f"transformed records exceed max_results={max_results}",
                    )

            return _success(
                result=records,
                records=records,
                count=len(records),
                scanned=len(items),
                skipped=skipped,
                field_count=len(normalized_rules),
            )
        if op == "data_collection_info":
            items = _collection(value)
            return _success(
                result=len(items),
                length=len(items),
                empty=not bool(items),
            )

        if op == "data_collection_get":
            items = _collection(value)
            raw_index = index_value if index_value is not None else params.get("index", 0)
            try:
                index = int(raw_index)
            except Exception as exc:
                raise StructuredDataRuntimeError(
                    DATA_COLLECTION_INDEX_INVALID,
                    f"index must be an integer, got {raw_index!r}",
                ) from exc
            allow_negative = bool(params.get("allow_negative", False))
            if index < 0 and allow_negative:
                index = len(items) + index
            if index < 0 or index >= len(items):
                policy = str(params.get("out_of_bounds", "failure") or "failure")
                if policy == "default":
                    default = deepcopy(params.get("default_value"))
                    return _success(
                        result=default,
                        item=default,
                        found=False,
                        index=index,
                        length=len(items),
                        used_default=True,
                    )
                raise StructuredDataRuntimeError(
                    DATA_COLLECTION_INDEX_OUT_OF_BOUNDS,
                    f"index={index} length={len(items)}",
                )
            item = deepcopy(items[index])
            return _success(
                result=item,
                item=item,
                found=True,
                index=index,
                length=len(items),
            )

        if op in {
            "data_collection_find",
            "data_collection_filter",
            "data_collection_quantifier",
            "data_collection_project",
        }:
            items = _collection(value)
            _require_scan_bound(items, params)
            field_path = params.get("field_path", "")
            expected = (
                deepcopy(expected_value)
                if expected_is_bound
                else deepcopy(params.get("expected_value"))
            )

            if op == "data_collection_project":
                missing_policy = str(params.get("missing_policy", "failure") or "failure")
                max_results = _result_limit(params)
                projected: list[Any] = []
                for item in items:
                    found, selected = resolve_structured_path(item, field_path)
                    if not found:
                        if missing_policy == "skip":
                            continue
                        if missing_policy == "default":
                            selected = deepcopy(params.get("default_value"))
                        else:
                            raise StructuredDataRuntimeError(
                                DATA_PATH_NOT_FOUND,
                                f"path {field_path!r} missing during projection",
                            )
                    projected.append(deepcopy(selected))
                    if len(projected) > max_results:
                        raise StructuredDataRuntimeError(
                            DATA_COLLECTION_RESULT_LIMIT_EXCEEDED,
                            f"projection results exceed max_results={max_results}",
                        )
                return _success(
                    result=projected,
                    values=projected,
                    count=len(projected),
                    scanned=len(items),
                )

            operator = params.get("operator", "equals")

            if op == "data_collection_find":
                for index, item in enumerate(items):
                    if _predicate(
                        item,
                        field_path=field_path,
                        operator=operator,
                        expected=expected,
                    ):
                        selected = deepcopy(item)
                        return _success(
                            result=selected,
                            item=selected,
                            found=True,
                            index=index,
                            scanned=index + 1,
                        )
                return _success(
                    result=None,
                    item=None,
                    found=False,
                    index=-1,
                    scanned=len(items),
                )

            if op == "data_collection_filter":
                max_results = _result_limit(params)
                selected_items: list[Any] = []
                for item in items:
                    if _predicate(
                        item,
                        field_path=field_path,
                        operator=operator,
                        expected=expected,
                    ):
                        selected_items.append(deepcopy(item))
                        if len(selected_items) > max_results:
                            raise StructuredDataRuntimeError(
                                DATA_COLLECTION_RESULT_LIMIT_EXCEEDED,
                                f"filter results exceed max_results={max_results}",
                            )
                return _success(
                    result=selected_items,
                    items=selected_items,
                    count=len(selected_items),
                    scanned=len(items),
                    empty=not bool(selected_items),
                )

            mode = str(params.get("mode", "any") or "any").strip().lower()
            if mode not in {"any", "all"}:
                raise StructuredDataRuntimeError(
                    DATA_QUANTIFIER_MODE_UNSUPPORTED,
                    f"mode must be any/all, got {mode!r}",
                )
            matches = [
                _predicate(
                    item,
                    field_path=field_path,
                    operator=operator,
                    expected=expected,
                )
                for item in items
            ]
            matched = any(matches) if mode == "any" else all(matches)
            return _success(
                result=bool(matched),
                matched=bool(matched),
                mode=mode,
                scanned=len(items),
                match_count=sum(1 for item in matches if item),
            )

        return _failure(
            "STRUCTURED_DATA_OP_UNSUPPORTED",
            f"unsupported structured-data op={op!r}",
        )

    except StructuredDataRuntimeError as exc:
        return _failure(exc.code, exc.detail)


__all__ = [
    "STRUCTURED_DATA_RUNTIME_SCHEMA",
    "STRUCTURED_DATA_RUNTIME_CONTRACT",
    "STRUCTURED_DATA_OPS",
    "DATA_OBJECT_TYPE_REQUIRED",
    "DATA_OBJECT_KEY_INVALID",
    "DATA_OBJECT_VALUE_REQUIRED",
    "DATA_OBJECT_DUPLICATE_KEY",
    "DATA_OBJECT_DUPLICATE_POLICY_UNSUPPORTED",
    "DATA_OBJECT_FIELD_LIMIT_EXCEEDED",
    "DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE",
    "DATA_OBJECT_VALUE_LIMIT_EXCEEDED",
    "DATA_SCALAR_TYPE_REQUIRED",
    "DATA_PARSE_MODE_UNSUPPORTED",
    "DATA_PARSE_EMPTY",
    "DATA_PARSE_INVALID",
    "DATA_PARSE_DEFAULT_INVALID",
    "DATA_PARSE_TEXT_TOO_LONG",
    "DATA_COLLECTION_TYPE_REQUIRED",
    "DATA_PATH_INVALID",
    "DATA_PATH_NOT_FOUND",
    "DATA_COLLECTION_INDEX_INVALID",
    "DATA_COLLECTION_INDEX_OUT_OF_BOUNDS",
    "DATA_COLLECTION_SCAN_LIMIT_EXCEEDED",
    "DATA_COLLECTION_RESULT_LIMIT_EXCEEDED",
    "DATA_ASSOCIATION_METRIC_UNSUPPORTED",
    "DATA_ASSOCIATION_COORDINATE_INVALID",
    "DATA_ASSOCIATION_DISTANCE_INVALID",
    "DATA_ASSOCIATION_NO_MATCH",
    "DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED",
    "DATA_PREDICATE_OPERATOR_UNSUPPORTED",
    "DATA_PREDICATE_TYPE_UNSUPPORTED",
    "DATA_QUANTIFIER_MODE_UNSUPPORTED",
    "DATA_COLLECTION_TRANSFORM_RULES_REQUIRED",
    "DATA_COLLECTION_TRANSFORM_RULE_INVALID",
    "DATA_COLLECTION_TRANSFORM_DUPLICATE_KEY",
    "DATA_COLLECTION_TRANSFORM_POLICY_UNSUPPORTED",
    "MAX_STRUCTURED_DATA_SCAN_LIMIT",
    "MAX_STRUCTURED_DATA_RESULT_LIMIT",
    "MAX_STRUCTURED_DATA_TEXT_LENGTH",
    "MAX_STRUCTURED_DATA_OBJECT_FIELDS",
    "MAX_STRUCTURED_DATA_JSON_DEPTH",
    "MAX_STRUCTURED_DATA_JSON_NODES",
    "MAX_STRUCTURED_DATA_ASSOCIATION_COMPARISONS",
    "StructuredDataExecutionResult",
    "StructuredDataRuntimeError",
    "resolve_structured_path",
    "execute_structured_data_operation",
]
