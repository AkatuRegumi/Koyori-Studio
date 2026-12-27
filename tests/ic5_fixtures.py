"""Deterministic fixtures using the existing compiler, Runner and recording input.

No success callback supplies terminal truth: every Receipt is obtained from the
real application owner. Scene changes exercise the existing IC4 verifier.
"""
from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import time
from types import SimpleNamespace

from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Edge, load_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
from automation_studio.action_effect_verification import causal_scene_boundary, causal_effect_verdict
from automation_studio.saved_blueprint_executable_identity import capture_saved_blueprint_executable_identity
from automation_studio.product_run_viewmodel import thaw_value
import json


def with_effect_boundary(project):
    """Add a declared observable effect to historical learning test Blueprints."""
    if any(n.id == "ic5_before" for n in project.nodes):
        return project
    authored_action = next((n for n in project.nodes if n.spec.startswith("input.")), None)
    previous_entry = project.entry_node
    start = next((n for n in project.nodes if n.id == previous_entry and n.spec == "core.start"), None)
    if start is not None:
        edge = next(e for e in project.edges if e.kind == "exec" and e.src_node == previous_entry)
        previous_entry = edge.dst_node
        project.edges.remove(edge)
        project.edges.append(BlueprintV2Edge("ic5_e_start", "exec", start.id, "success", "ic5_target", "exec_in"))
    failure = str(project.meta.get("self_authoring_environment_contract", {}).get("failure_reason") or "NO_EFFECT")
    declared = project.meta.get("self_authoring_environment_contract", {}).get("verification", {})
    if "self_authoring_environment_contract" in project.meta and not declared:
        declared = {"scene_path": "facts.done", "operator": "==", "expected": True, "require_fresh": True}
        project.meta["self_authoring_environment_contract"]["verification"] = declared
    if declared and declared.get("operator") not in {"==", "eq", "truthy", "falsy"}:
        # Recording fixtures prove an exact transition to the configured value.
        # Keep that stronger equality explicit instead of attributing another
        # predicate solely from a matching Goal label.
        declared["operator"] = "=="
    policy = next((r.value for r in project.resources if r.resource_type == "supervised_desktop_io_policy"), None)
    action_spec, action_params = "input.key_press", {"key": "a", "duration": 0.0}
    if policy and "type_text" in policy.get("allowed_actions", []):
        action_spec, action_params = "input.type_text", {"text": "recording", "interval_ms": 0}
        policy["max_actions"] += 1
        policy["max_action_burst"] += 1
        project.edges.extend([replace(e, id=e.id + ".ic5", dst_node="ic5_action")
            for e in tuple(project.edges) if e.kind == "resource" and e.dst_node == previous_entry])
    project.nodes.extend([
        BlueprintV2Node("ic5_target", "data.literal", "Target", Position(),
            {"value": {"metadata": {"target_identity": "recording-target"}}}),
        BlueprintV2Node("ic5_before", "orchestrator.scene_state_source", "Before", Position(),
            {"source_id": "recording_scene", "required_fresh": True}),
        BlueprintV2Node("ic5_action", action_spec, "Action", Position(), action_params),
        BlueprintV2Node("ic5_verify", "perception.verify_action_effect", "Effect", Position(),
            {"effect_kind": "scene_path_equals", "scene_path": declared.get("scene_path", "facts.done"),
             "expected_value": declared.get("expected", True), "timeout_ms": 80}),
        BlueprintV2Node("ic5_negative", "core.fail", "Negative", Position(), {"reason": failure}),
    ])
    project.edges.extend([
        BlueprintV2Edge("ic5_e_target", "exec", "ic5_target", "success", "ic5_before", "exec_in"),
        BlueprintV2Edge("ic5_e_pre", "exec", "ic5_before", "success", "ic5_action", "exec_in"),
        BlueprintV2Edge("ic5_e_action", "exec", "ic5_action", "success", "ic5_verify", "exec_in"),
        BlueprintV2Edge("ic5_d_scene", "data", "ic5_before", "scene_state", "ic5_verify", "scene_state"),
        BlueprintV2Edge("ic5_d_receipt", "data", "ic5_action", "action_receipt", "ic5_verify", "action_receipt"),
        BlueprintV2Edge("ic5_d_target", "data", "ic5_target", "value", "ic5_verify", "action_target"),
        BlueprintV2Edge("ic5_e_yes", "exec", "ic5_verify", "success", previous_entry, "exec_in"),
        BlueprintV2Edge("ic5_e_no", "exec", "ic5_verify", "timeout", "ic5_negative", "exec_in"),
        BlueprintV2Edge("ic5_e_unknown", "exec", "ic5_verify", "failure", "ic5_negative", "exec_in"),
    ])
    if start is None:
        project.entry_node = "ic5_target"
    original = authored_action
    if original is not None:
        # Verify the existing authored action itself; an earlier unrelated proof
        # must never be promoted as evidence for a later, unverified input.
        if policy:
            policy["max_actions"] -= 1
            policy["max_action_burst"] -= 1
        original_success = next((e for e in project.edges if e.kind == "exec"
            and e.src_node == original.id and e.src_port == "success"), None)
        successor = original_success.dst_node if original_success else "ic5_complete"
        if original_success:
            original_success.dst_node = "ic5_verify"
        else:
            project.nodes.append(BlueprintV2Node("ic5_complete", "core.log", params={"message": "verified action"}))
            project.edges.append(BlueprintV2Edge("ic5_e_terminal_action", "exec", original.id, "success", "ic5_verify", "exec_in"))
        project.nodes = [n for n in project.nodes if n.id != "ic5_action"]
        project.edges = [e for e in project.edges if not (e.src_node == "ic5_action" or e.dst_node == "ic5_action")]
        project.edges.append(BlueprintV2Edge("ic5_e_authored", "exec", "ic5_before", "success", previous_entry, "exec_in"))
        for e in project.edges:
            if e.id == "ic5_d_receipt": e.src_node = original.id
            if e.id == "ic5_e_yes": e.dst_node = successor
        project.edges.append(BlueprintV2Edge("ic5_d_receipt", "data", original.id, "action_receipt", "ic5_verify", "action_receipt"))
    return project


def scene(value, *, frame="before", at=None):
    at = time.monotonic() if at is None else at
    return {"fresh": True, "frame_id": frame, "observed_at_ms": int(at * 1000),
        "facts": {"done": value}, "perception": {"frame_manifest": {
            "frame_id": frame, "materialization_id": "recording", "source_generation": 1,
            "backend_generation": 1, "window_generation": 1, "captured_at_monotonic": at}}}


def recording_observation_port(host, provider):
    """Replace the observation I/O port, preserving the real Host/Context owner.

    Fixtures supply sensor samples only. The product verifier and application
    record decide whether they establish an admissible effect.
    """
    from automation_studio.resident_environment_context import ResidentObservationResult
    def observe():
        raw = provider()
        raw = raw if isinstance(raw, dict) else vars(raw)
        observed = ResidentObservationResult(schema="recording_observation", contract="recording-only",
            ok=raw.get("ok", False), reason=raw.get("reason", ""), configured_mode="on_demand",
            effective_mode="on_demand", observation_session_id=raw.get("observation_session_id", "recording"),
            source_blueprint_path=raw.get("source_blueprint_path", ""), observed_at_ms=raw.get("observed_at_ms", 0),
            scene_state=deepcopy(raw.get("scene_state", {})), session_summary=raw.get("session_summary", {}))
        with host._environment_context._lock:
            host._environment_context._last_observation = deepcopy(dict(observed.scene_state))
        return observed
    host._environment_context.observe_fresh_once = observe
    return observe


def effect_services(*, negative=False, project=None):
    count = 0
    issued = 0.0
    declared = (project.meta.get("self_authoring_environment_contract", {}).get("verification", {}) if project else {})
    def observation(value, frame="before"):
        observed = scene(value, frame=frame)
        parts = declared.get("scene_path", "facts.done").split(".")
        parent = observed
        for key in parts[:-1]: parent = parent.setdefault(key, {})
        expected = declared.get("expected", True)
        parent[parts[-1]] = expected if value else (not expected if isinstance(expected, bool) else 0.0)
        return observed
    def observe(**_):
        return {"ok": True, "scene_state": observation(bool(issued) and not negative)}
    def awaiter(**_):
        nonlocal count
        while time.monotonic() <= issued:
            time.sleep(.002)
        count += 1
        after = observation(not negative, frame=f"after-{count}")
        return {"ok": True, "status": "fresh", "scene_state": after,
            "frame_manifest": after["perception"]["frame_manifest"]}
    def recording_input(node, plan):
        nonlocal issued
        issued = time.monotonic()
        return SimpleNamespace(ok=True, detail="recording-only input", input_result={
            "ok": True, "action": "key_press", "dry_run": False, "backend": "recording",
            "metadata": {"physical_input_issued": True,
                "input_dispatch_issued_at_monotonic": issued,
                "input_dispatch_issue_anchor_contract": "output_backend_input_dispatch_issued_monotonic_v0_1",
                "input_dispatch_completed_at_monotonic": time.monotonic()}})
    windows = []
    if project:
        from automation_studio.services.window_service import WindowInfo, RectInfo
        for resource in project.resources:
            if resource.resource_type == "window_binding":
                binding = resource.value
                windows.append(WindowInfo(len(windows) + 1, binding.get("title_match", {}).get("value", "recording"),
                    RectInfo(0, 0, 640, 480), client_rect=RectInfo(0, 0, 640, 480),
                    class_name=binding.get("window_class", ""), process_executable=binding.get("process_executable", "")))
    window_service = SimpleNamespace(is_windows=True, list_windows=lambda **_: windows,
        is_window_minimized=lambda _: False)
    policy = bool(project and any(r.resource_type == "supervised_desktop_io_policy" for r in project.resources))
    transport = None
    if policy:
        from tests.test_ic1_application_run_ownership import RecordingTransport
        transport = RecordingTransport()
        execute = transport.execute
        def record_dispatch(request):
            nonlocal issued
            issued = time.monotonic()
            result = execute(request)
            result.metadata.update(physical_input_issued=True, input_dispatch_issued_at_monotonic=issued,
                input_dispatch_issue_anchor_contract="output_backend_input_dispatch_issued_monotonic_v0_1")
            return result
        transport.execute = record_dispatch
    return RuntimeServiceBundle(scene_state_provider=observe, observation_barrier_awaiter=awaiter,
        input_executor=None if policy else recording_input, input_service=transport,
        input_window_service=window_service, capture_window_service=window_service,
        input_sleep_fn=lambda _: None,
        probe_executor=lambda *_: SimpleNamespace(ok=True, matched=True, detail="recording probe", recognition_result={}))


@lru_cache(maxsize=512)
def _owned_run(path, content_hash, run_id, negative):
    owner = CanonicalApplicationRunService()
    from automation_studio.resident_application_host import ResidentApplicationHost
    host = ResidentApplicationHost(application_service=owner)
    baseline = scene(False)
    baseline["ui"] = {"target_clicked": False}
    project = load_blueprint_v2(path)
    declared = project.meta.get("self_authoring_environment_contract", {}).get("verification", {})
    if declared.get("scene_path"):
        parent = baseline
        parts = declared["scene_path"].split(".")
        for part in parts[:-1]: parent = parent.setdefault(part, {})
        expected = declared.get("expected", True)
        parent[parts[-1]] = not expected if isinstance(expected, bool) else 0.0
    recording_observation_port(host, lambda: {"ok": True, "scene_state": baseline})
    host.observe_environment_fresh_once()
    outcome = host.run(CanonicalApplicationRunRequest(project_path=Path(path),
        requested_run_id=run_id, skip_wait=True, max_steps=200),
        services=effect_services(negative=negative, project=load_blueprint_v2(path)), detailed_view_projection=True)
    owner._recording_verification_host = host
    owner._recording_verification_baseline = baseline
    return owner, outcome


def owned_run(path, run_id, *, negative=False):
    path = Path(path).resolve()
    return _owned_run(str(path), sha256(path.read_bytes()).hexdigest(), run_id, negative)


def typed_verification(receipt, *, contract=None):
    while time.monotonic() <= receipt["run_started_monotonic"]:
        time.sleep(.002)
    contract = deepcopy(contract or {"scene_path": "facts.done", "operator": "eq", "expected": True})
    run_id = receipt["run_id"]
    anchor = receipt["run_started_monotonic"]
    before, after = scene(False, at=anchor - .001), scene(True, frame="post", at=time.monotonic())
    boundary = causal_scene_boundary(before, after, run_id=run_id, action_id=run_id,
        action_started_monotonic=anchor)
    return {"source_run_id": run_id, "verification_contract": contract,
        "observed": True, "fresh_observation": True,
        "causal_verification": causal_effect_verdict(boundary, before_satisfied=False,
            after_satisfied=True, values_observed=True, effect_contract=contract)}


def action_facts(owner, outcome, *, session_id="fixture.session", requested=True, contract=None, verification_ref="", postcondition_template=None):
    receipt = owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
    pinned = capture_saved_blueprint_executable_identity(receipt["source_blueprint_path"])
    verification = recorded_verification(owner, receipt, contract=contract, guided=bool(postcondition_template))
    if postcondition_template:
        verification = {**deepcopy(postcondition_template["verification_result"]), **verification}
    run = {"run_id": outcome.run_id, "lifecycle_state": "SUCCEEDED",
        "blueprint_path": pinned["blueprint_path"], "verified_executable_identity": pinned,
        "receipt_summary": list(outcome.view_model.receipt_summary),
        "executable_identity_pinned_before_submission": True, "terminal_executable_identity_confirmed": True,
        "terminal_blueprint_identity_schema": pinned["blueprint_identity_schema"],
        "terminal_blueprint_identity": pinned["blueprint_identity"],
        "canonical_product_service": True, "unique_runner": True, "second_runner": False}
    post = {**deepcopy(postcondition_template or {}), "requested": requested, "observed": True if requested else None,
        "verification_result": verification if requested else {},
        "verification_contract": verification["verification_contract"] if requested else {}}
    if postcondition_template and requested:
        post.update(verification_contract_ref=verification["verification_contract_ref"],
            expected_postcondition_ref=verification["verification_contract_ref"])
    payload = {"stage": "completed", "session_id": session_id, "verification_ref": verification_ref,
        "run": run, "postcondition": post}
    ref = "teaching-action-attempt-result:sha256:" + sha256(json.dumps(payload, ensure_ascii=False,
        sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    return {"present": True, "semantic_effect_verified": requested, "run": run,
        "postcondition": post, "result_ref": ref, "registered_action_evidence": payload,
        "canonical_owner_receipt": receipt}


def recorded_verification(owner, receipt, *, contract=None, guided=False):
    from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
    host = owner._recording_verification_host
    baseline = owner._recording_verification_baseline
    contract = deepcopy(contract or {"scene_path": "facts.done", "operator": "eq", "expected": True,
        "require_fresh": True, "settle_seconds": 0.0})
    def observe():
        while time.monotonic() <= receipt["run_started_monotonic"]:
            time.sleep(.002)
        after = scene(True, frame="recorded-post")
        after["ui"] = {"target_clicked": True}
        parent = after
        parts = contract["scene_path"].split(".")
        for part in parts[:-1]: parent = parent.setdefault(part, {})
        parent[parts[-1]] = True if contract.get("operator") == "truthy" else False if contract.get("operator") == "falsy" else contract.get("expected")
        return {"ok": True, "scene_state": after}
    recording_observation_port(host, observe)
    from automation_studio.guided_teaching_product_postcondition_verification import GuidedTeachingProductPostconditionVerifier
    verifier = GuidedTeachingProductPostconditionVerifier(host) if guided else SceneStatePostconditionVerifier(host)
    result = verifier.verify({"run": {"run_id": receipt["run_id"]},
        "expected_postcondition": contract, "before_scene_state": baseline})
    owner.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=result)
    return result
