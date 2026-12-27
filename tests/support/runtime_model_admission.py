from __future__ import annotations

from pathlib import Path

from automation_studio.runtime_model_admission_product import (
    ADMISSION_ADMITTED,
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)


def admit_all_ready_runtime_model_bindings(
    target_blueprint_path: str | Path,
    *,
    reason: str = "test fixture explicit runtime model admission",
) -> list[dict]:
    """Use the real RM1 product API to admit every current READY exact binding.

    This is test setup only; it deliberately performs the same explicit durable
    transitions that a human product action would create.  It is not a runtime
    bypass and never mutates approval/binding/artifact truth.
    """

    target = Path(target_blueprint_path)
    context = inspect_runtime_model_admission_context(target)
    rows = [dict(item) for item in list(context.get("bindings", []) or [])]
    assert rows, "explicit runtime model admission fixture requires at least one saved binding"
    assert all(row.get("binding_status") == "ready" for row in rows), context
    committed: list[dict] = []
    for row in rows:
        result = submit_runtime_model_admission(
            target,
            action="admit",
            observer_profile_id=str(row["observer_profile_id"]),
            observer_id=str(row["observer_id"]),
            expected_target_blueprint_sha256=str(context["target_blueprint_sha256"]),
            expected_model_resource_id=str(row["model_resource_id"]),
            expected_resource_revision=str(row["resource_revision"]),
            expected_artifact_sha256=str(row["artifact_sha256"]),
            expected_admission_revision=int(row.get("admission_revision", 0) or 0),
            reason=reason,
        )
        assert result.get("state") == ADMISSION_ADMITTED, result
        committed.append(dict(result))
    return committed
