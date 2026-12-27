from __future__ import annotations

"""Deterministic BE2 provider worker fixture.

Validation/test fixture only. It exercises the same JSON adapter protocol as a real
replaceable provider without requiring any external model service.
"""

import base64
from hashlib import sha256
import json
import sys
import time
from typing import Any, Mapping

BRAIN_PROVIDER_WORKER_REQUEST_SCHEMA = "brain_provider_worker_request_v0_1"
BRAIN_PROVIDER_WORKER_RESULT_SCHEMA = "brain_provider_worker_result_v0_1"
BRAIN_PROVIDER_CANDIDATE_SCHEMA = "brain_provider_candidate_v0_1"
BRAIN_INTENT_CANDIDATE_SCHEMA = "brain_intent_candidate_v0_1"




_CAPABILITY_TAG_HINTS: dict[str, tuple[str, ...]] = {
    "resident.body.capability_catalog.search": ("catalog", "capability", "discovery"),
    "resident.body.capability_catalog.expand": ("catalog", "capability", "exact"),
    "resident.body.workspace.search": ("workspace", "search", "source"),
    "resident.body.workspace.read": ("workspace", "read", "source"),
    "resident.body.health.snapshot": ("health", "proprioception"),
    "resident.body.application.snapshot": ("application", "foreground", "state"),
    "resident.body.startup_context.snapshot": ("startup", "continuity"),
    "resident.body.workspace.registered_task_catalog.search": ("workspace", "task", "catalog", "discovery"),
    "resident.body.workspace.registered_task_catalog.expand": ("workspace", "task", "catalog", "exact"),
    "resident.body.workspace.guarded_replace": ("workspace", "edit", "atomic_replace"),
    "resident.body.workspace.run_registered_task": ("workspace", "registered_task", "build", "test"),
    "resident.body.workspace.log.read": ("workspace", "task", "log"),
}

_CAPABILITY_RESULT_SCHEMAS: dict[str, str] = {
    "resident.body.capability_catalog.search": "resident_body_capability_catalog_search_result_v0_1",
    "resident.body.capability_catalog.expand": "resident_body_capability_catalog_expand_result_v0_1",
    "resident.body.workspace.search": "resident_body_workspace_search_result_v0_1",
    "resident.body.workspace.read": "resident_body_workspace_read_result_v0_1",
    "resident.body.health.snapshot": "resident_body_health_snapshot_v0_1",
    "resident.body.workspace.registered_task_catalog.search": "resident_body_workspace_registered_task_catalog_search_result_v0_1",
    "resident.body.workspace.registered_task_catalog.expand": "resident_body_workspace_registered_task_catalog_expand_result_v0_1",
    "resident.body.workspace.guarded_replace": "resident_body_workspace_guarded_replace_result_v0_1",
    "resident.body.workspace.run_registered_task": "resident_body_workspace_registered_task_result_v0_1",
    "resident.body.workspace.log.read": "resident_body_workspace_log_read_result_v0_1",
}

_PUBLIC_TOOL_RESULT_SCHEMA = "brain_tool_workspace_capability_public_result_v0_1"


def _tool_result_payloads(context: list[dict[str, Any]], capability_ref: str) -> list[dict[str, Any]]:
    target_schema = _CAPABILITY_RESULT_SCHEMAS.get(str(capability_ref or ""), "")
    if not target_schema:
        return []
    rows: list[dict[str, Any]] = []
    for item in context:
        payload = item.get("payload", {})
        if not isinstance(payload, dict):
            continue
        if str(item.get("source_schema", "") or "") != _PUBLIC_TOOL_RESULT_SCHEMA:
            continue
        if str(payload.get("schema", "") or "") != _PUBLIC_TOOL_RESULT_SCHEMA:
            continue
        if str(payload.get("output_schema", "") or "") != target_schema:
            continue
        rows.append(payload)
    rows.sort(key=lambda row: (int(row.get("completed_at_ms", 0) or 0), str(row.get("result_id", ""))))
    return rows



def _capability_handle_from_context(
    context: list[dict[str, Any]],
    requested_capability: str,
    *,
    catalog_results_only: bool = False,
) -> str:
    required = set(_CAPABILITY_TAG_HINTS.get(str(requested_capability or ""), ()))
    if not required:
        return ""
    matches: list[str] = []

    def consider_card(card: Any) -> None:
        if not isinstance(card, dict):
            return
        handle = str(card.get("capability_handle", "") or "")
        tags = {str(tag or "").strip().lower() for tag in list(card.get("semantic_tags", []) or [])}
        if handle.startswith("body.cap.") and required.issubset(tags) and handle not in matches:
            matches.append(handle)

    for item in context:
        payload = item.get("payload", {})
        if not isinstance(payload, dict):
            continue
        if not catalog_results_only and str(item.get("kind", "")) == "AVAILABLE_CAPABILITY":
            consider_card(payload)
        if str(item.get("source_schema", "")) == _PUBLIC_TOOL_RESULT_SCHEMA:
            output = payload.get("output", {})
            if not isinstance(output, dict):
                continue
            # Only product-owned capability-catalog public results may introduce
            # callable cards into the replaceable-Brain discovery shelf.
            if str(payload.get("output_schema", "") or "") not in {
                _CAPABILITY_RESULT_SCHEMAS["resident.body.capability_catalog.search"],
                _CAPABILITY_RESULT_SCHEMAS["resident.body.capability_catalog.expand"],
            }:
                continue
            for row in list(output.get("matches", []) or []):
                consider_card(row)
            consider_card(output.get("capability"))
    if len(matches) != 1:
        return ""
    return matches[0]


def _emit(payload: Mapping[str, Any]) -> int:
    sys.stdout.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()
    return 0


def main() -> int:
    try:
        raw = sys.stdin.buffer.read()
        envelope = json.loads(raw.decode("utf-8"))
        if not isinstance(envelope, dict) or envelope.get("schema") != BRAIN_PROVIDER_WORKER_REQUEST_SCHEMA:
            raise ValueError("BE2_FIXTURE_REQUEST_SCHEMA_INVALID")
        provider_id = str(envelope.get("provider_id", "") or "")
        model_id = str(envelope.get("model_id", "") or "")
        turn = envelope.get("turn")
        settings = envelope.get("settings", {})
        if not isinstance(turn, dict) or not isinstance(settings, dict):
            raise ValueError("BE2_FIXTURE_REQUEST_INVALID")
        request_id = str(turn.get("request_id", "") or "")
        sleep_ms = int(settings.get("sleep_ms", 0) or 0)
        if sleep_ms > 0:
            time.sleep(min(sleep_ms, 30_000) / 1000.0)
        mode = str(settings.get("mode", "candidate") or "candidate")
        if mode == "require_sensory_attachment":
            attachments = turn.get("sensory_attachments", [])
            if not isinstance(attachments, list) or len(attachments) != int(settings.get("expected_attachment_count", 1) or 1):
                raise ValueError("BE2_FIXTURE_SENSORY_ATTACHMENT_COUNT_INVALID")
            required_kind = str(settings.get("required_attachment_kind", "") or "").strip().upper()
            for item in attachments:
                if not isinstance(item, dict):
                    raise ValueError("BE2_FIXTURE_SENSORY_ATTACHMENT_INVALID")
                descriptor = item.get("attachment", {})
                if not isinstance(descriptor, dict):
                    raise ValueError("BE2_FIXTURE_SENSORY_DESCRIPTOR_INVALID")
                if required_kind and str(descriptor.get("kind", "") or "").upper() != required_kind:
                    raise ValueError("BE2_FIXTURE_SENSORY_KIND_MISMATCH")
                if any(key in item for key in ("path", "file_path", "filesystem_path", "local_path")):
                    raise ValueError("BE2_FIXTURE_FILESYSTEM_PATH_EXPOSED")
                if descriptor.get("filesystem_path_exposed") is not False:
                    raise ValueError("BE2_FIXTURE_FILESYSTEM_PATH_FLAG_INVALID")
                raw = base64.b64decode(str(item.get("data_base64", "") or ""), validate=True)
                actual = "sha256:" + sha256(raw).hexdigest()
                if actual != str(descriptor.get("content_sha256", "") or ""):
                    raise ValueError("BE2_FIXTURE_SENSORY_CONTENT_HASH_MISMATCH")
            if turn.get("raw_media_embedded_in_context") is not False:
                raise ValueError("BE2_FIXTURE_RAW_MEDIA_CONTEXT_FLAG_INVALID")
        if mode == "worker_error":
            return _emit(
                {
                    "schema": BRAIN_PROVIDER_WORKER_RESULT_SCHEMA,
                    "ok": False,
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "request_id": request_id,
                    "candidate": None,
                    "error_code": "FIXTURE_PROVIDER_UNAVAILABLE",
                    "detail": "Deterministic provider fixture requested unavailable mode.",
                }
            )
        if mode == "protocol_extra_field":
            payload = {
                "schema": BRAIN_PROVIDER_WORKER_RESULT_SCHEMA,
                "ok": True,
                "provider_id": provider_id,
                "model_id": model_id,
                "request_id": request_id,
                "candidate": {},
                "error_code": "",
                "detail": "",
                "runtime_plan": {"forbidden": True},
            }
            return _emit(payload)

        intent_kind = str(settings.get("intent_kind", "RESPOND") or "RESPOND")
        summary_prefix = str(settings.get("summary_prefix", provider_id) or provider_id)
        contextual_subject_ref = str(turn.get("goal_ref", "") or "")
        contextual_candidate_ref = f"brain.intent.fixture.{provider_id}.{request_id}"
        contextual_evidence_refs = [
            str(item.get("ref", ""))
            for item in list(turn.get("context", []) or [])
            if isinstance(item, dict) and str(item.get("kind", "")) == "FRESH_EVIDENCE"
        ][:4]
        contextual_arguments: dict[str, Any] = {}
        contextual_capability_handle = ""
        requested_capability = ""
        intent_summary = f"{summary_prefix}: propose one typed advisory intent"
        if mode == "resident_minimal_body_search_read_health_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]

            def _fresh_refs():
                return [
                    str(item.get("ref", ""))
                    for item in context
                    if str(item.get("kind", "")) in {"WORLD_STATE", "FRESH_EVIDENCE", "RECENT_ACTION_RESULT", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"}
                    and str(item.get("freshness", "")) == "FRESH"
                    and str(item.get("ref", ""))
                ][:8]

            search_rows_public = _tool_result_payloads(context, "resident.body.workspace.search")
            read_rows_public = _tool_result_payloads(context, "resident.body.workspace.read")
            health_rows_public = _tool_result_payloads(context, "resident.body.health.snapshot")
            search_result = search_rows_public[-1] if search_rows_public else None
            read_result = read_rows_public[-1] if read_rows_public else None
            health_result = health_rows_public[-1] if health_rows_public else None

            if health_result is not None:
                intent_kind = "COMPLETE"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.complete.{request_id}"
                contextual_evidence_refs = []
                summary_prefix = "V4.447 Resident minimal body complete"
            else:
                if read_result is not None:
                    requested_capability = "resident.body.health.snapshot"
                    contextual_arguments = {}
                    intent_summary = "body health"
                elif search_result is not None:
                    requested_capability = "resident.body.workspace.read"
                    search_payload = search_result
                    search_output = search_payload.get("output", {}) if isinstance(search_payload, dict) else {}
                    rows = search_output.get("results", []) if isinstance(search_output, dict) else []
                    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
                        raise ValueError("BE2_FIXTURE_V447_WORKSPACE_SEARCH_RESULT_MISSING")
                    resource_ref = str(rows[0].get("resource_ref", "") or "")
                    if not resource_ref.startswith("res.src."):
                        raise ValueError("BE2_FIXTURE_V447_RESOURCE_REF_INVALID")
                    contextual_arguments = {"resource_ref": resource_ref, "start_line": 1, "max_lines": 24}
                    intent_summary = f"{resource_ref} lines 1-24"
                else:
                    requested_capability = "resident.body.workspace.search"
                    contextual_arguments = {"query": "resident_brain_lifecycle", "limit": 8}
                    intent_summary = "resident_brain_lifecycle"

                # V4.446 decoupled authoritative capability admission from the
                # bounded BE1 top-k projection.  This deterministic fixture
                # therefore names the exact product capability/binding pair
                # even when that capability is not present in the current
                # prompt subset.  BE3/EC2 still validate both against the
                # authoritative product catalog; the fixture gains no new
                # execution authority from knowing these stable identifiers.
                binding_ids = {
                    "resident.body.workspace.search": "resident.body.binding.workspace.search",
                    "resident.body.workspace.read": "resident.body.binding.workspace.read",
                    "resident.body.health.snapshot": "resident.body.binding.health.snapshot",
                }
                contextual_candidate_ref = binding_ids.get(requested_capability, "")
                contextual_subject_ref = requested_capability
                contextual_evidence_refs = _fresh_refs()
                intent_kind = "REQUEST_REASONING"
                if not contextual_candidate_ref or not contextual_evidence_refs:
                    raise ValueError("BE2_FIXTURE_V447_REASONING_GROUNDING_MISSING")
                summary_prefix = "V4.447 Resident minimal body"
        elif mode == "resident_rtu1_discover_task_edit_build_fix_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            try:
                turn_number = int(str(turn.get("turn_id", "")).split(".")[3])
            except Exception as exc:
                raise ValueError("BE2_FIXTURE_RTU1_TURN_ID_INVALID") from exc

            def _outputs(capability_ref: str) -> list[dict[str, Any]]:
                rows: list[tuple[int, dict[str, Any]]] = []
                for payload in _tool_result_payloads(context, capability_ref):
                    if str(payload.get("status", "")) != "SUCCEEDED":
                        continue
                    output = payload.get("output", {})
                    if isinstance(output, dict):
                        rows.append((int(payload.get("completed_at_ms", 0) or 0), output))
                rows.sort(key=lambda pair: pair[0])
                return [row for _, row in rows]

            requested_capability = ""
            contextual_arguments = {}
            if turn_number == 1:
                requested_capability = "resident.body.capability_catalog.search"
                contextual_arguments = {
                    "query": "workspace source search read edit registered task build test log catalog",
                    "limit": 8,
                }
                intent_summary = "Discover product-issued handles for the bounded workspace repair workflow."
            elif turn_number == 2:
                cap = _outputs("resident.body.capability_catalog.search")[-1]
                task_catalog_handle = ""
                for row in cap.get("matches", []) if isinstance(cap.get("matches", []), list) else []:
                    if not isinstance(row, dict):
                        continue
                    tags = {str(tag or "").strip().lower() for tag in list(row.get("semantic_tags", []) or [])}
                    handle = str(row.get("capability_handle", "") or "")
                    if {"workspace", "task", "catalog", "discovery"}.issubset(tags) and handle.startswith("body.cap."):
                        task_catalog_handle = handle
                        break
                if not task_catalog_handle:
                    raise ValueError("BE2_FIXTURE_RTU1_TASK_CATALOG_CAPABILITY_NOT_DISCOVERED")
                requested_capability = "resident.body.workspace.registered_task_catalog.search"
                contextual_arguments = {"query": "calculator pytest build test", "limit": 5}
                intent_summary = "Search registered tasks without knowing any task_ref in advance."
            elif turn_number == 3:
                catalog = _outputs("resident.body.workspace.registered_task_catalog.search")[-1]
                matches = catalog.get("matches", [])
                if not isinstance(matches, list) or not matches or not isinstance(matches[0], dict):
                    raise ValueError("BE2_FIXTURE_RTU1_TASK_CATALOG_MATCH_MISSING")
                contextual_arguments = {"task_ref": str(matches[0].get("task_ref", "") or "")}
                requested_capability = "resident.body.workspace.registered_task_catalog.expand"
                intent_summary = "Expand the task_ref returned by the product registered-task catalog."
            elif turn_number in {4, 7, 12, 15}:
                requested_capability = "resident.body.workspace.search"
                contextual_arguments = {"query": "calc.py", "limit": 5}
                intent_summary = "Find the current calc.py through the authorized workspace search surface."
            elif turn_number in {5, 8, 13, 16}:
                search = _outputs("resident.body.workspace.search")[-1]
                resource_ref = ""
                for row in search.get("results", []) if isinstance(search.get("results", []), list) else []:
                    if isinstance(row, dict) and str(row.get("display_name", "")) == "calc.py":
                        resource_ref = str(row.get("resource_ref", "") or "")
                        break
                if not resource_ref:
                    raise ValueError("BE2_FIXTURE_RTU1_CALC_RESOURCE_MISSING")
                requested_capability = "resident.body.workspace.read"
                contextual_arguments = {"resource_ref": resource_ref, "start_line": 1, "max_lines": 80}
                intent_summary = "Read the current calc.py using the opaque resource ref just issued by workspace search."
            elif turn_number in {6, 14}:
                read = _outputs("resident.body.workspace.read")[-1]
                content = str(read.get("content", "") or "")
                if turn_number == 6:
                    if "return a - b" not in content:
                        raise ValueError("BE2_FIXTURE_RTU1_ADD_DEFECT_NOT_VISIBLE")
                    patch = {"kind": "replace_exact", "old": "def add(a, b):\n    return a - b", "new": "def add(a, b):\n    return a + b", "expected_occurrences": 1}
                    intent_summary = "Fix add only so the first discovered test run still exposes the independent mul defect."
                else:
                    if "return a + b" not in content or "return a * b" in content:
                        raise ValueError("BE2_FIXTURE_RTU1_MUL_DEFECT_NOT_VISIBLE")
                    patch = {"kind": "replace_exact", "old": "def mul(a, b):\n    return a + b", "new": "def mul(a, b):\n    return a * b", "expected_occurrences": 1}
                    intent_summary = "Fix mul after the failed test log has been inspected."
                requested_capability = "resident.body.workspace.guarded_replace"
                contextual_arguments = {
                    "resource_ref": str(read.get("resource_ref", "") or ""),
                    "expected_sha256": str(read.get("content_digest", "") or ""),
                    "patch": [patch],
                }
            elif turn_number in {9, 17}:
                requested_capability = "resident.body.workspace.registered_task_catalog.search"
                contextual_arguments = {"query": "calculator pytest build test", "limit": 5}
                intent_summary = "Refresh product task discovery immediately before a registered test run."
            elif turn_number in {10, 18}:
                catalog = _outputs("resident.body.workspace.registered_task_catalog.search")[-1]
                matches = catalog.get("matches", [])
                if not isinstance(matches, list) or not matches or not isinstance(matches[0], dict):
                    raise ValueError("BE2_FIXTURE_RTU1_TASK_MATCH_MISSING_BEFORE_RUN")
                read = _outputs("resident.body.workspace.read")[-1]
                requested_capability = "resident.body.workspace.run_registered_task"
                contextual_arguments = {
                    "task_ref": str(matches[0].get("task_ref", "") or ""),
                    "arguments": {},
                    "tested_resources": [{
                        "resource_ref": str(read.get("resource_ref", "") or ""),
                        "expected_sha256": str(read.get("content_digest", "") or ""),
                    }],
                }
                intent_summary = "Run the task_ref just returned by the task catalog against the freshly read source hash."
            elif turn_number == 11:
                task = _outputs("resident.body.workspace.run_registered_task")[-1]
                if str(task.get("status", "") or "") != "FAILED":
                    raise ValueError(f"BE2_FIXTURE_RTU1_EXPECTED_FIRST_TEST_FAILURE:{task.get('status')}")
                requested_capability = "resident.body.workspace.log.read"
                contextual_arguments = {"log_ref": str(task.get("log_ref", "") or ""), "offset": 0, "max_chars": 12000}
                intent_summary = "Read the expected first registered-test failure through its opaque log reference."
            elif turn_number == 19:
                task = _outputs("resident.body.workspace.run_registered_task")[-1]
                if str(task.get("status", "") or "") != "PASSED":
                    raise ValueError(f"BE2_FIXTURE_RTU1_FINAL_TEST_NOT_PASSED:{task.get('status')}")
                intent_kind = "COMPLETE"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.rtu1.complete.{request_id}"
                contextual_evidence_refs = []
                contextual_arguments = {}
                intent_summary = "RTU1R opaque-handle discoverability and controlled edit/build closure complete."
                summary_prefix = "V4.453 RTU1R deterministic workflow complete"
            else:
                raise ValueError(f"BE2_FIXTURE_RTU1_UNEXPECTED_TURN:{turn_number}")

            if intent_kind != "COMPLETE":
                # RTU1R provider-facing contract: the deterministic Brain selects one
                # product-issued opaque capability_handle plus typed arguments.  It no
                # longer authors binding identity or evidence/constraint provenance.
                contextual_subject_ref = ""
                contextual_candidate_ref = ""
                contextual_evidence_refs = []
                intent_kind = "REQUEST_REASONING"
                summary_prefix = "V4.453 RTU1R product-owned capability mediation"
        elif mode == "resident_controlled_edit_build_fix_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]

            def _fresh_refs_v4471() -> list[str]:
                return [
                    str(item.get("ref", ""))
                    for item in context
                    if str(item.get("kind", "")) in {"WORLD_STATE", "FRESH_EVIDENCE", "RECENT_ACTION_RESULT", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"}
                    and str(item.get("freshness", "")) == "FRESH"
                    and str(item.get("ref", ""))
                ][:8]

            def _results(capability_ref: str) -> list[dict[str, Any]]:
                return _tool_result_payloads(context, capability_ref)

            search_rows = _results("resident.body.workspace.search")
            read_rows = _results("resident.body.workspace.read")
            edit_rows = _results("resident.body.workspace.guarded_replace")
            task_rows = _results("resident.body.workspace.run_registered_task")
            log_rows = _results("resident.body.workspace.log.read")

            # This fixture validates one exact happy-path product closure.  Do not
            # accidentally treat an EC2 failure or a controlled-workspace business
            # rejection as if it were a successful prior step; doing so only creates
            # misleading empty arguments on later turns.  Real Brains may of course
            # reason about/recover from these typed failures, but the deterministic
            # graduation fixture should fail at the first unexpected boundary.
            def _fixture_output(
                rows: list[dict[str, Any]],
                *,
                step: str,
                allowed_business_statuses: set[str] | None = None,
            ) -> dict[str, Any]:
                if not rows:
                    return {}
                latest = rows[-1]
                if str(latest.get("status", "")) != "SUCCEEDED":
                    raise ValueError(
                        f"BE2_FIXTURE_V4471_{step}_EC2_{str(latest.get('status', '') or 'UNKNOWN')}:"
                        f"{str(latest.get('reason', '') or '')[:256]}"
                    )
                output = latest.get("output", {})
                if not isinstance(output, dict):
                    raise ValueError(f"BE2_FIXTURE_V4471_{step}_OUTPUT_INVALID")
                if allowed_business_statuses is not None:
                    business_status = str(output.get("status", "") or "")
                    if business_status not in allowed_business_statuses:
                        raise ValueError(
                            f"BE2_FIXTURE_V4471_{step}_BUSINESS_{business_status or 'MISSING'}"
                        )
                return output

            search_output_checked = _fixture_output(search_rows, step="SEARCH") if search_rows else {}
            read_output_checked = _fixture_output(read_rows, step="READ") if read_rows else {}
            edit_output_checked = (
                _fixture_output(edit_rows, step="EDIT", allowed_business_statuses={"APPLIED"})
                if edit_rows else {}
            )
            task_output_checked = (
                _fixture_output(task_rows, step="TASK", allowed_business_statuses={"FAILED", "PASSED"})
                if task_rows else {}
            )
            log_output_checked = _fixture_output(log_rows, step="LOG") if log_rows else {}

            requested_capability = ""
            if task_rows:
                latest_task_output = task_output_checked
                if str(latest_task_output.get("status", "")) == "PASSED":
                    intent_kind = "COMPLETE"
                    contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                    contextual_candidate_ref = f"brain.intent.fixture.complete.{request_id}"
                    contextual_evidence_refs = []
                    contextual_arguments = {}
                    intent_summary = "V4.447.1 controlled edit/build closure complete"
                    summary_prefix = "V4.447.1 Resident controlled workspace complete"
                elif len(edit_rows) >= 2 and len(task_rows) == 1:
                    requested_capability = "resident.body.workspace.run_registered_task"
                    edit_output = edit_output_checked
                    resource_ref = str(edit_output.get("resource_ref", "") or "")
                    after_sha = str(edit_output.get("after_sha256", "") or "")
                    contextual_arguments = {
                        "task_ref": "task.pytest",
                        "arguments": {},
                        "tested_resources": [{"resource_ref": resource_ref, "expected_sha256": after_sha}],
                    }
                    intent_summary = "Run the registered pytest task against the second edited calc.py hash."
                elif len(task_rows) == 1 and log_rows:
                    requested_capability = "resident.body.workspace.guarded_replace"
                    first_edit_output = edit_output_checked
                    resource_ref = str(first_edit_output.get("resource_ref", "") or "")
                    after_sha = str(first_edit_output.get("after_sha256", "") or "")
                    contextual_arguments = {
                        "resource_ref": resource_ref,
                        "expected_sha256": after_sha,
                        "patch": [{
                            "kind": "replace_exact",
                            "old": "def mul(a, b):\n    return a + b",
                            "new": "def mul(a, b):\n    return a * b",
                            "expected_occurrences": 1,
                        }],
                    }
                    intent_summary = "Fix the remaining mul implementation after reading the failed test log."
                elif len(task_rows) == 1:
                    requested_capability = "resident.body.workspace.log.read"
                    task_output = task_output_checked
                    log_ref = str(task_output.get("log_ref", "") or "")
                    contextual_arguments = {"log_ref": log_ref, "offset": 0, "max_chars": 12000}
                    intent_summary = "Read the registered test failure log through its same-session opaque log reference."
            if intent_kind != "COMPLETE":
                if not requested_capability:
                    if edit_rows:
                        requested_capability = "resident.body.workspace.run_registered_task"
                        edit_output = edit_output_checked
                        resource_ref = str(edit_output.get("resource_ref", "") or "")
                        after_sha = str(edit_output.get("after_sha256", "") or "")
                        contextual_arguments = {
                            "task_ref": "task.pytest",
                            "arguments": {},
                            "tested_resources": [{"resource_ref": resource_ref, "expected_sha256": after_sha}],
                        }
                        intent_summary = "Run the registered pytest task against the first edited calc.py hash."
                    elif read_rows:
                        requested_capability = "resident.body.workspace.guarded_replace"
                        read_output = read_output_checked
                        resource_ref = str(read_output.get("resource_ref", "") or "")
                        content_sha = str(read_output.get("content_digest", "") or "")
                        contextual_arguments = {
                            "resource_ref": resource_ref,
                            "expected_sha256": content_sha,
                            "patch": [{
                                "kind": "replace_exact",
                                "old": "def add(a, b):\n    return a - b",
                                "new": "def add(a, b):\n    return a + b",
                                "expected_occurrences": 1,
                            }],
                        }
                        intent_summary = "Fix only add first so the first registered test run still exposes the independent mul defect."
                    elif search_rows:
                        requested_capability = "resident.body.workspace.read"
                        search_output = search_output_checked
                        rows = search_output.get("results", []) if isinstance(search_output, dict) else []
                        resource_ref = ""
                        for row in rows if isinstance(rows, list) else []:
                            if isinstance(row, dict) and str(row.get("display_name", "")) == "calc.py":
                                resource_ref = str(row.get("resource_ref", "") or "")
                                break
                        if not resource_ref:
                            raise ValueError("BE2_FIXTURE_V4471_CALC_RESOURCE_MISSING")
                        intent_summary = f"{resource_ref} lines 1-80"
                    else:
                        requested_capability = "resident.body.workspace.search"
                        intent_summary = "calc.py"

                binding_ids = {
                    "resident.body.workspace.search": "resident.body.binding.workspace.search",
                    "resident.body.workspace.read": "resident.body.binding.workspace.read",
                    "resident.body.workspace.guarded_replace": "resident.body.binding.workspace.guarded_replace",
                    "resident.body.workspace.run_registered_task": "resident.body.binding.workspace.run_registered_task",
                    "resident.body.workspace.log.read": "resident.body.binding.workspace.log.read",
                }
                contextual_candidate_ref = binding_ids.get(requested_capability, "")
                contextual_subject_ref = requested_capability
                contextual_evidence_refs = _fresh_refs_v4471()
                intent_kind = "REQUEST_REASONING"
                if not contextual_candidate_ref or not contextual_evidence_refs:
                    raise ValueError("BE2_FIXTURE_V4471_REASONING_GROUNDING_MISSING")
                summary_prefix = "V4.447.1 Resident controlled workspace"
        elif mode == "resident_wake_reentry_revalidate_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            wake_items = [
                item for item in context
                if str(item.get("kind", "") or "") == "SELF_CONTEXT"
                and isinstance(item.get("payload"), dict)
                and bool(item.get("payload", {}).get("fresh_wake_reentry", False))
            ]
            if len(wake_items) != 1:
                raise ValueError("BE2_FIXTURE_V449_WAKE_REENTRY_CONTEXT_MISSING")
            payload = wake_items[0].get("payload", {})
            if payload.get("fresh_request_required") is not True or payload.get("fresh_evidence_required") is not True:
                raise ValueError("BE2_FIXTURE_V449_FRESH_REVALIDATION_FLAGS_MISSING")
            if payload.get("stale_execution_tickets_invalidated") is not True:
                raise ValueError("BE2_FIXTURE_V449_STALE_TICKETS_NOT_INVALIDATED")
            if payload.get("old_request_resumed") is not False or payload.get("old_run_resumed") is not False:
                raise ValueError("BE2_FIXTURE_V449_OLD_WORK_RESUMED")
            if not str(payload.get("revalidation_digest", "") or "").startswith("sha256:"):
                raise ValueError("BE2_FIXTURE_V449_REVALIDATION_DIGEST_MISSING")
            if payload.get("unknown_effect") is not True:
                raise ValueError("BE2_FIXTURE_V449_UNKNOWN_EFFECT_NOT_SURFACED")
            if payload.get("unknown_effect_must_be_reassessed_before_retry") is not True:
                raise ValueError("BE2_FIXTURE_V449_UNKNOWN_EFFECT_REASSESSMENT_MISSING")
            intent_kind = "COMPLETE"
            contextual_subject_ref = str(turn.get("goal_ref", "") or "")
            contextual_candidate_ref = f"brain.intent.fixture.v449.complete.{request_id}"
            contextual_evidence_refs = []
            summary_prefix = "V4.449 Fresh wake re-entry reassessed"
        elif mode == "resident_lifecycle_respond_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            published = any(
                str(item.get("source_schema", "") or "") == "resident_brain_response_publication_v0_1"
                or str(item.get("ref", "") or "").startswith("resident.response.delivered.")
                for item in context
            )
            if published:
                intent_kind = "COMPLETE"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.oc2.respond.complete.{request_id}"
                contextual_evidence_refs = []
                contextual_arguments = {}
                intent_summary = "OC2 response publication observed; bounded task can complete."
                summary_prefix = "OC2 Resident response complete"
            else:
                intent_kind = "RESPOND"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.oc2.respond.{request_id}"
                contextual_evidence_refs = []
                contextual_arguments = {"text": "我已经可以从 Resident Brain 正式开口啦。"}
                intent_summary = "Tell the user the bounded Resident Brain response."
                summary_prefix = "OC2 Resident response"

        elif mode == "resident_lifecycle_ask_user_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            replied = any(
                str(item.get("source_schema", "") or "") == "resident_brain_user_reply_v0_1"
                or str(item.get("ref", "") or "").startswith("resident.user.reply.")
                for item in context
            )
            if replied:
                intent_kind = "COMPLETE"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.oc2.ask.complete.{request_id}"
                contextual_evidence_refs = []
                contextual_arguments = {}
                intent_summary = "OC2 explicit user reply observed; bounded task can complete."
                summary_prefix = "OC2 Resident user reply complete"
            else:
                intent_kind = "ASK_USER"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.oc2.ask.{request_id}"
                contextual_evidence_refs = []
                contextual_arguments = {"question": "你希望我接下来先做哪一步？"}
                intent_summary = "Ask the user one explicit bounded question."
                summary_prefix = "OC2 Resident user query"

        elif mode == "resident_lifecycle_action_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            action_complete = any(
                str(item.get("kind", "") or "") == "RECENT_ACTION_RESULT"
                or str(item.get("ref", "") or "").startswith("brain.action.result.")
                for item in context
            )
            if action_complete:
                intent_kind = "COMPLETE"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.p2s5.complete.{request_id}"
                contextual_evidence_refs = []
                summary_prefix = "V4.478 Resident Player-2 action complete"
            else:
                intent_kind = "PROPOSE_ACTION"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.p2s5.action.{request_id}"
                contextual_evidence_refs = [
                    str(item.get("ref", ""))
                    for item in context
                    if str(item.get("kind", "")) in {
                        "WORLD_STATE", "FRESH_EVIDENCE", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"
                    }
                    and str(item.get("freshness", "")) == "FRESH"
                    and str(item.get("ref", ""))
                ][:4]
                summary_prefix = "V4.478 Resident Player-2 action"
        elif mode == "resident_lifecycle_observe_then_complete":
            context = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            observation_complete = any(
                str(item.get("source_schema", "") or "") == "brain_observation_result_v0_1"
                or str(item.get("ref", "") or "").startswith("brain.observation.result.")
                for item in context
            )
            if observation_complete:
                intent_kind = "COMPLETE"
                contextual_subject_ref = str(turn.get("goal_ref", "") or "")
                contextual_candidate_ref = f"brain.intent.fixture.complete.{request_id}"
                contextual_evidence_refs = []
            else:
                capability = next(
                    (item for item in context if str(item.get("kind", "")) == "AVAILABLE_CAPABILITY"
                     and isinstance(item.get("payload"), dict)
                     and str(item.get("payload", {}).get("request_contract", {}).get("intent_kind", "")) == "REQUEST_OBSERVATION"),
                    None,
                )
                if capability is None:
                    raise ValueError("BE2_FIXTURE_RESIDENT_OBSERVATION_CAPABILITY_MISSING")
                payload = capability.get("payload", {})
                request_contract = payload.get("request_contract", {}) if isinstance(payload, dict) else {}
                intent_kind = "REQUEST_OBSERVATION"
                contextual_subject_ref = str(request_contract.get("subject_ref", "") or capability.get("ref", "") or "")
                contextual_candidate_ref = str(request_contract.get("candidate_ref", "") or "")
                contextual_evidence_refs = [
                    str(item.get("ref", ""))
                    for item in context
                    if str(item.get("kind", "")) in {"WORLD_STATE", "FRESH_EVIDENCE", "RECENT_ACTION_RESULT", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"}
                    and str(item.get("freshness", "")) == "FRESH"
                ][:4]
                if not contextual_subject_ref or not contextual_candidate_ref or not contextual_evidence_refs:
                    raise ValueError("BE2_FIXTURE_RESIDENT_OBSERVATION_GROUNDING_MISSING")
        if intent_kind == "REQUEST_REASONING":
            context_for_handle = [item for item in list(turn.get("context", []) or []) if isinstance(item, dict)]
            # The V4.447 adjacent fixture intentionally proves RTU1R's portable
            # two-stage discovery path rather than depending on incidental BE1
            # top-k visibility.  Bootstrap catalog search itself may come from the
            # advertised capability shelf; every non-bootstrap body handle must
            # have been returned by an authoritative catalog result first.
            contextual_capability_handle = _capability_handle_from_context(
                context_for_handle,
                requested_capability,
                catalog_results_only=(
                    mode == "resident_minimal_body_search_read_health_then_complete"
                    and requested_capability != "resident.body.capability_catalog.search"
                ),
            )
            if not contextual_capability_handle and requested_capability != "resident.body.capability_catalog.search":
                catalog_handle = _capability_handle_from_context(
                    context_for_handle,
                    "resident.body.capability_catalog.search",
                )
                if catalog_handle:
                    desired = requested_capability
                    requested_capability = "resident.body.capability_catalog.search"
                    contextual_capability_handle = catalog_handle
                    query_terms = _CAPABILITY_TAG_HINTS.get(desired, ("capability",))
                    contextual_arguments = {"query": " ".join(query_terms), "limit": 8}
                    intent_summary = f"Discover a product-issued handle for semantic capability: {' '.join(query_terms)}."
            if contextual_capability_handle:
                # RTU1R product-facing identity: the deterministic provider fixture
                # emits the same single opaque handle shape expected from real Brains.
                contextual_subject_ref = ""
                contextual_candidate_ref = ""
                contextual_evidence_refs = []

        candidate = {
            "schema": BRAIN_PROVIDER_CANDIDATE_SCHEMA,
            "request_id": request_id,
            "session_id": str(turn.get("session_id", "") or ""),
            "turn_id": str(turn.get("turn_id", "") or ""),
            "goal_ref": str(turn.get("goal_ref", "") or ""),
            "context_digest": str(turn.get("context_digest", "") or ""),
            "disposition": "CANDIDATE",
            "summary": f"{summary_prefix}: bounded provider candidate",
            "intent": {
                "schema": BRAIN_INTENT_CANDIDATE_SCHEMA,
                "intent_kind": intent_kind,
                "summary": (intent_summary if mode in {"resident_minimal_body_search_read_health_then_complete", "resident_controlled_edit_build_fix_then_complete", "resident_rtu1_discover_task_edit_build_fix_then_complete"} and intent_kind == "REQUEST_REASONING" else f"{summary_prefix}: propose one typed advisory intent"),
                "capability_handle": contextual_capability_handle,
                "subject_ref": contextual_subject_ref,
                "candidate_ref": contextual_candidate_ref,
                "evidence_refs": contextual_evidence_refs,
                "constraint_refs": ([] if contextual_capability_handle else (["brain.constraints.current-turn"] if turn.get("constraints") else [])),
                "confidence": float(settings.get("confidence", 0.75) or 0.75),
                **(
                    {"arguments": contextual_arguments}
                    if (
                        (
                            mode in {
                                "resident_minimal_body_search_read_health_then_complete",
                                "resident_controlled_edit_build_fix_then_complete",
                                "resident_rtu1_discover_task_edit_build_fix_then_complete",
                            }
                            and intent_kind == "REQUEST_REASONING"
                        )
                        or mode in {
                            "resident_lifecycle_respond_then_complete",
                            "resident_lifecycle_ask_user_then_complete",
                        }
                    )
                    else {}
                ),
            },
            "error_code": "",
        }
        if mode == "tamper_digest":
            candidate["context_digest"] = "sha256:" + "0" * 64
        elif mode == "candidate_extra_authority":
            assert isinstance(candidate["intent"], dict)
            candidate["intent"]["runtime_plan"] = {"forbidden": True}
        elif mode == "no_action":
            candidate["disposition"] = "NO_ACTION"
            candidate["intent"] = None
            candidate["summary"] = f"{summary_prefix}: no action candidate"
        return _emit(
            {
                "schema": BRAIN_PROVIDER_WORKER_RESULT_SCHEMA,
                "ok": True,
                "provider_id": provider_id,
                "model_id": model_id,
                "request_id": request_id,
                "candidate": candidate,
                "error_code": "",
                "detail": "",
            }
        )
    except Exception as exc:
        return _emit(
            {
                "schema": BRAIN_PROVIDER_WORKER_RESULT_SCHEMA,
                "ok": False,
                "provider_id": str(locals().get("provider_id", "fixture.invalid") or "fixture.invalid"),
                "model_id": str(locals().get("model_id", "fixture.invalid") or "fixture.invalid"),
                "request_id": str(locals().get("request_id", "fixture.invalid") or "fixture.invalid"),
                "candidate": None,
                "error_code": "FIXTURE_EXCEPTION",
                "detail": f"{type(exc).__name__}: {exc}",
            }
        )


if __name__ == "__main__":
    raise SystemExit(main())
