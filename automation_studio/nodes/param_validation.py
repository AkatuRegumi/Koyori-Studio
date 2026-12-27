from __future__ import annotations

"""Strict validation for values authored against ``ParamSpec``.

The validator is intentionally small and fail-closed.  It validates only the
parameter types currently declared by Automation Studio's canonical NodeSpec
registry and never coerces model-/UI-authored values.  Runtime code therefore
receives the same value that passed authoring validation.
"""

from dataclasses import dataclass
from math import isfinite
from typing import Any

from .specs import ParamSpec

SUPPORTED_PARAM_TYPES = frozenset({"string", "path", "bool", "int", "float", "choice", "json"})


@dataclass(frozen=True, slots=True)
class ParamValidationDiagnostic:
    """Structured ParamSpec diagnostic emitted at the canonical validation source."""

    code: str
    parameter: str
    message: str

    def format(self) -> str:
        return f"{self.code}: {self.message}"


def _param_diag(code: str, param: ParamSpec, message: str) -> ParamValidationDiagnostic:
    return ParamValidationDiagnostic(str(code), str(param.name or ""), str(message))


def _json_value_error(value: Any, path: str = "$") -> str | None:
    if value is None or isinstance(value, (str, bool, int)):
        return None
    if isinstance(value, float):
        return None if isfinite(value) else f"{path}: non-finite float is not valid JSON data"
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            error = _json_value_error(item, f"{path}[{index}]")
            if error:
                return error
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{path}: JSON object key must be string, got {type(key).__name__}"
            error = _json_value_error(item, f"{path}.{key}")
            if error:
                return error
        return None
    return f"{path}: value of type {type(value).__name__} is not JSON-compatible"


def validate_param_value_diagnostics(
    param: ParamSpec, value: Any
) -> tuple[ParamValidationDiagnostic, ...]:
    """Return structured diagnostics for one exact authored value.

    This is the canonical machine-readable companion to ``validate_param_value``.
    The legacy string API is preserved by formatting these same diagnostics, so
    callers do not need a second parser or a second parameter validator.
    """

    name = str(param.name or "")
    param_type = str(param.param_type or "").strip()
    errors: list[ParamValidationDiagnostic] = []

    if param_type not in SUPPORTED_PARAM_TYPES:
        return (
            _param_diag(
                "PARAM_TYPE_UNSUPPORTED",
                param,
                f"param {name!r} declares unsupported type {param_type!r}",
            ),
        )

    if value is None:
        if param.required:
            return (
                _param_diag(
                    "PARAM_REQUIRED_VALUE_MISSING",
                    param,
                    f"param {name!r} may not be null",
                ),
            )
        return ()

    type_ok = True
    if param_type in {"string", "path"}:
        type_ok = isinstance(value, str)
    elif param_type == "bool":
        type_ok = isinstance(value, bool)
    elif param_type == "int":
        type_ok = isinstance(value, int) and not isinstance(value, bool)
    elif param_type == "float":
        type_ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if type_ok and not isfinite(float(value)):
            errors.append(
                _param_diag(
                    "PARAM_VALUE_NONFINITE",
                    param,
                    f"param {name!r} must be finite",
                )
            )
    elif param_type == "choice":
        type_ok = True
    elif param_type == "json":
        json_error = _json_value_error(value)
        if json_error:
            errors.append(
                _param_diag(
                    "PARAM_JSON_INVALID",
                    param,
                    f"param {name!r}: {json_error}",
                )
            )

    if not type_ok:
        errors.append(
            _param_diag(
                "PARAM_TYPE_MISMATCH",
                param,
                f"param {name!r} expects {param_type}, got {type(value).__name__}",
            )
        )
        return tuple(errors)

    if param.choices is not None and value not in param.choices:
        errors.append(
            _param_diag(
                "PARAM_CHOICE_INVALID",
                param,
                f"param {name!r} value {value!r} is not one of {list(param.choices)!r}",
            )
        )

    if param_type in {"int", "float"} and isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if isfinite(number):
            if param.min_value is not None and number < float(param.min_value):
                errors.append(
                    _param_diag(
                        "PARAM_VALUE_BELOW_MIN",
                        param,
                        f"param {name!r} value {value!r} < {param.min_value!r}",
                    )
                )
            if param.max_value is not None and number > float(param.max_value):
                errors.append(
                    _param_diag(
                        "PARAM_VALUE_ABOVE_MAX",
                        param,
                        f"param {name!r} value {value!r} > {param.max_value!r}",
                    )
                )

    return tuple(errors)


def validate_param_value(param: ParamSpec, value: Any) -> tuple[str, ...]:
    """Return the long-standing stable string diagnostics for one authored value."""

    return tuple(item.format() for item in validate_param_value_diagnostics(param, value))


def explicit_float_param(value: Any, default: float) -> float:
    """Parse an explicit numeric parameter without coercing legal 0/0.0 to default."""

    if value is None or isinstance(value, bool):
        return float(default)
    if isinstance(value, str) and not value.strip():
        return float(default)
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return float(default)
    return parsed if isfinite(parsed) else float(default)


def explicit_int_param(value: Any, default: int) -> int:
    """Parse an explicit integer parameter without coercing legal 0 to default."""

    if value is None or isinstance(value, bool):
        return int(default)
    if isinstance(value, str) and not value.strip():
        return int(default)
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return int(default)
    return int(parsed) if isfinite(parsed) else int(default)


__all__ = [
    "SUPPORTED_PARAM_TYPES",
    "ParamValidationDiagnostic",
    "explicit_float_param",
    "explicit_int_param",
    "validate_param_value",
    "validate_param_value_diagnostics",
]
