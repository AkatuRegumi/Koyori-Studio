"""Failure -> existing Brain ABI -> reviewed candidate -> canonical revalidation.

Recording input/sensors and a deterministic constrained Provider only. No final
verdict, terminal receipt, learning qualification or library membership is faked.
"""
from copy import deepcopy
from hashlib import sha256
import json
import time
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, assign_new_project_editing_identity, save_blueprint_v2
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.brain_authoring_contract import BRAIN_AUTHORING_TYPED_EDIT_SCHEMA
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
from automation_studio.existing_skill_iterative_edit import load_existing_saved_skill_for_brain_edit, edit_existing_saved_skill, execute_existing_saved_skill_canonically, project_existing_skill_failure_for_brain
from automation_studio.nodes import default_registry
from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.blueprint_v2.models import BlueprintInterfaceDefinition, BlueprintInterfacePort, BlueprintInterfaceBinding
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from tests.ic5_fixtures import scene
from tests.test_s1_strategy_memory_product_loop import isolated_product_data

REGRESSION_META = {"tiers": ("focused", "brain_authoring"), "area": "s3_failure_typed_edit",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}
ALLOWED = ("core.start", "data.literal", "orchestrator.scene_state_source", "input.key_press",
    "perception.verify_action_effect", "core.log", "core.fail")


def _source(folder, family):
    nodes = [BlueprintV2Node("start", "core.start"),
        BlueprintV2Node("target", "data.literal", params={"value": {"metadata": {
            "target_identity": "recording-target", "available_commands": ["a", "b"]}}}),
        BlueprintV2Node("before", "orchestrator.scene_state_source", params={"source_id": "recording", "required_fresh": True}),
        BlueprintV2Node("wrong", "input.key_press", params={"key": "a", "duration": 0.0}),
        BlueprintV2Node("verify", "perception.verify_action_effect", params={"effect_kind": "scene_path_equals",
            "scene_path": "facts.done", "expected_value": True, "timeout_ms": 20}),
        BlueprintV2Node("done", "core.log", params={"message": "effect verified"}),
        BlueprintV2Node("fail", "core.fail", params={"reason": "TARGET_NOT_ACHIEVED"})]
    if family == "connection":
        nodes.append(BlueprintV2Node("correct", "input.key_press", params={"key": "b", "duration": 0.0}))
    pairs = [("start", "success", "target"), ("target", "success", "before"),
        ("before", "success", "wrong"), ("wrong", "success", "verify"),
        ("verify", "success", "done"), ("verify", "timeout", "fail"), ("verify", "failure", "fail")]
    if family == "connection":
        pairs.append(("correct", "success", "verify"))
    edges = [BlueprintV2Edge(f"e{i}", "exec", a, port, b, "exec_in") for i, (a, port, b) in enumerate(pairs)]
    for i, (a, port, dstport) in enumerate([("before", "scene_state", "scene_state"),
            ("target", "value", "action_target"), ("wrong", "action_receipt", "action_receipt")]):
        edges.append(BlueprintV2Edge(f"d{i}", "data", a, port, "verify", dstport))
    project = BlueprintV2Project(name="Recorded editable skill", entry_node="start", nodes=nodes, edges=edges,
        settings={"real_input": False, "dry_run": True}, meta={"goal_revision": "1"})
    assign_new_project_editing_identity(project)
    project.blueprint_interface = BlueprintInterfaceDefinition("interface.recording", "definition.recording", "",
        ports=[BlueprintInterfacePort("in", direction="input", edge_kind="exec", port_type="exec"),
            BlueprintInterfacePort("out", direction="output", edge_kind="exec", port_type="exec")],
        bindings=[BlueprintInterfaceBinding("in", "target", "exec_in"), BlueprintInterfaceBinding("out", "done", "success")])
    project.blueprint_interface.revision_or_hash = canonical_interface_revision(project.blueprint_interface)
    project.project_capability_exports = [derive_current_capability_export(project, capability_id="skill.recording")]
    path = folder / "stable.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


class _World:
    def __init__(self, mode="normal"):
        self.mode, self.value, self.frames, self.issued = mode, False, 0, 0.0
        self.keys = []

    def observe(self, **_):
        self.frames += 1
        sample = scene(self.value, frame=f"recording:{self.frames}")
        if self.mode == "unknown" and self.issued:
            sample["facts"] = {}
        return {"ok": True, "scene_state": sample}

    def input(self, node, plan):
        self.issued = time.monotonic()
        self.keys.append(node.params["key"])
        if self.mode == "exception":
            raise RuntimeError("CAPTURE_ERROR: C:/Users/private/capture-source")
        if self.mode == "cancel":
            self.owner.command(self.owner.active_run_ids()[0], "cancel", reason="recording physical takeover")
        self.value = node.params["key"] == "b" and self.mode != "rejected"
        return SimpleNamespace(ok=True, detail="recording input port", input_result={
            "ok": True, "action": "key_press", "dry_run": False, "backend": "recording",
            "metadata": {"physical_input_issued": True,
                "input_dispatch_issued_at_monotonic": self.issued,
                "input_dispatch_issue_anchor_contract": "output_backend_input_dispatch_issued_monotonic_v0_1",
                "input_dispatch_completed_at_monotonic": time.monotonic()}})

    def after(self, **_):
        sample = self.observe()["scene_state"]
        return {"ok": True, "status": "fresh", "scene_state": sample,
            "frame_manifest": sample["perception"]["frame_manifest"]}

    def services(self):
        return RuntimeServiceBundle(scene_state_provider=self.observe, input_executor=self.input,
            observation_barrier_awaiter=self.after)


def _provider(family, seen, *, invalid=False):
    from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
    def propose(payload):
        seen.append(deepcopy(payload))
        current = payload["repair_context"]["current_candidate"]
        wrong = next(row["existing_ref"] for row in current["nodes"]
            if row["authoring_id"] == "input.key_press" and row["params"]["key"] == "a")
        if family == "parameter":
            edits = [{"op": "SET_PARAM", "object_ref": {"existing_ref": wrong},
                "parameter": "key", "value": "b"}]
        else:
            correct = next(row["existing_ref"] for row in current["nodes"]
                if row["authoring_id"] == "input.key_press" and row["params"]["key"] == "b")
            edits = []
            for edge in current["connections"]:
                if edge["kind"] == "exec" and edge["dst_object_ref"] == {"existing_ref": wrong}:
                    edits += [{"op": "REMOVE_CONNECTION", **edge},
                        {"op": "ADD_CONNECTION", **edge, "dst_object_ref": {"existing_ref": correct}}]
                if edge["kind"] == "data" and edge["src_object_ref"] == {"existing_ref": wrong}:
                    edits += [{"op": "REMOVE_CONNECTION", **edge},
                        {"op": "ADD_CONNECTION", **edge, "src_object_ref": {"existing_ref": correct}}]
        if invalid:
            edits[0]["parameter"] = "real_input"
        patch = {"schema": BRAIN_AUTHORING_TYPED_EDIT_SCHEMA,
            "projection_revision": payload["authoring_projection"]["projection_revision"],
            "document_revision": payload["authoring_projection"]["document_revision"], "edits": edits}
        return ConstrainedGoalModelProviderResult(ok=True, provider_id=payload["provider_id"],
            model_id=payload["model_id"], request_id=payload["request_id"], candidate=patch,
            candidate_count=1, finish_reason="schema_complete", schema_constrained=True,
            direct_execution=False, side_effect_performed=False)
    return propose


def _propose(tmp_path, family, *, invalid=False):
    source = _source(tmp_path, family)
    original = source.read_bytes()
    owner = CanonicalApplicationRunService()
    world = _World()
    failed = owner.run(CanonicalApplicationRunRequest(source, skip_wait=True), services=world.services())
    assert world.keys == ["a"] and not failed.receipt.ok
    assert failed.receipt.semantic_verification["state"] != "VERIFIED"
    registry = default_registry()
    snapshot = load_existing_saved_skill_for_brain_edit(source, registry, allowed_authoring_ids=ALLOWED)
    seen = []
    artifact = edit_existing_saved_skill(snapshot, registry, provider=_provider(family, seen, invalid=invalid),
        goal_text="Reach the declared effect using the smallest legal edit.", locale="en-US",
        provider_id="recording.constrained", model_id="deterministic-recording-provider",
        failure_run=failed, evidence_owner=owner, candidate_path=tmp_path / "candidate.blueprint_v2.json")
    assert source.read_bytes() == original
    return owner, failed, artifact, seen, source, original


def _pending_review(tmp_path, owner, artifact, reuse):
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    review = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    verification = {"scene_path": "facts.done", "operator": "eq", "expected": True, "require_fresh": True}
    semantic = {"intent_family": "generic_action", "intent_signature": {"allowed_goal_intents": ["generic_action"]},
        "preconditions": [], "effect_signature": {"kind": "verified_scene_state_transition", **{
            key: value for key, value in verification.items() if key != "require_fresh"}},
        "verification": verification, "applicability": {"allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": ["SEND_INPUT"]}, "side_effect_policy": "SEND_INPUT"}
    candidate = review.propose_authored_candidate(blueprint_path=artifact.blueprint_path,
        blueprint_sha256=artifact.identity_after_edit["blueprint_sha256"], run_ref=reuse.run_id,
        proposer={"kind": "recording_constrained_brain", "identity": "recording.constrained"},
        capability_id="skill.recording", semantic_contract=semantic, postcondition_verification={}, evidence_owner=owner)
    assert not candidate["review"] and library.load().state["revision"] == 0
    with pytest.raises(ValueError, match="VERIFIED_EFFECT_REQUIRED|LIVE_VERIFICATION_REQUIRED"):
        review.approve_authored_candidate(candidate_id=candidate["candidate_id"],
            expected_candidate_hash=candidate["candidate_hash"], human_review_confirmed=True,
            review_ref="human:recording-review", evidence_owner=owner)
    assert not review.authored_candidate(candidate["candidate_id"])["review"]
    assert library.load().state["revision"] == 0
    return candidate


def _approve_test_review(tmp_path, artifact):
    reviewer = ReviewedLearnedCapabilityAdmissionService(library_repository=LearnedBehaviorLibraryRepository(tmp_path / "library"))
    record = reviewer.propose_edit_test_review(artifact)
    reviewer.decide_edit_test_review(review_id=record["review_id"], artifact=artifact, approve=True)
    return reviewer, record["review_id"]


@pytest.mark.parametrize("family", ["parameter", "connection"])
def test_failure_to_reviewed_typed_candidate_and_new_causal_run(tmp_path, family):
    owner, failed, artifact, seen, source, original = _propose(tmp_path, family)
    assert artifact.ok and artifact.source_run_id == failed.run_id and artifact.review_required
    payload = json.dumps(seen)
    assert str(source) not in payload and "recording-target" in payload
    assert "blueprint_path" not in seen[0]["repair_context"]["diagnostic"]["evidence"]
    assert artifact.identity_before_edit != artifact.identity_after_edit
    assert seen[0]["repair_context"]["diagnostic"]["evidence"]["run_id"] == failed.run_id
    diagnosis = seen[0]["repair_context"]["diagnostic"]["evidence"]
    assert diagnosis["error_code"] == "TARGET_NOT_ACHIEVED"
    assert diagnosis["terminal_effect"] == {"effect_state": "REJECTED", "before_satisfied": False,
        "after_satisfied": False, "values_observed": True}
    world = _World()
    with pytest.raises(ValueError, match="CANDIDATE_REVIEW_REQUIRED"):
        execute_existing_saved_skill_canonically(artifact, application_service=owner, services=world.services())
    assert not world.keys
    reviewer, reference = _approve_test_review(tmp_path, artifact)
    reuse = execute_existing_saved_skill_canonically(artifact, application_service=owner,
        candidate_review_ref=reference, review_owner=reviewer, services=world.services())
    assert reuse.ok and world.keys == ["b"]
    assert terminal_receipt_truth(reuse.receipt)["effect_state"] == "VERIFIED"
    assert failed.run_id != reuse.run_id and source.read_bytes() == original
    pending = _pending_review(tmp_path, owner, artifact, reuse)
    (tmp_path / "s3-evidence.json").write_text(json.dumps({"evidence_level": "RECORDING_ONLY",
        "provider": "DETERMINISTIC_CONSTRAINED_RECORDING", "original_receipt": failed.receipt.to_dict(),
        "proposal": artifact.to_dict(), "new_run": reuse.to_dict(), "review": pending}, indent=2), encoding="utf8")


@pytest.mark.parametrize("mode", ["unknown", "rejected"])
def test_compile_and_review_do_not_upgrade_unknown_or_rejected_effect(tmp_path, mode):
    owner, _, artifact, _, source, original = _propose(tmp_path, "parameter")
    world = _World(mode)
    reviewer, reference = _approve_test_review(tmp_path, artifact)
    reuse = execute_existing_saved_skill_canonically(artifact, application_service=owner,
        candidate_review_ref=reference, review_owner=reviewer, services=world.services())
    truth = terminal_receipt_truth(reuse.receipt)
    assert not truth["verified_learning_eligible"] and truth["effect_state"] != "VERIFIED"
    assert world.keys == ["b"] and source.read_bytes() == original
    _pending_review(tmp_path, owner, artifact, reuse)


def test_provider_cannot_write_input_permission_or_stable_source(tmp_path):
    with pytest.raises(ValueError):
        _propose(tmp_path, "parameter", invalid=True)
    assert not (tmp_path / "candidate.blueprint_v2.json").exists()


@pytest.mark.parametrize("mode", ["cancel", "exception"])
def test_failure_projection_preserves_interruption_and_redacts_raw_error_paths(tmp_path, mode):
    path = _source(tmp_path, "parameter")
    owner = CanonicalApplicationRunService()
    world = _World(mode)
    world.owner = owner
    outcome = owner.run(CanonicalApplicationRunRequest(path, skip_wait=True), services=world.services())
    snapshot = load_existing_saved_skill_for_brain_edit(path, default_registry(), allowed_authoring_ids=ALLOWED)
    if mode == "cancel":
        with pytest.raises(ValueError, match="INTERRUPTION_NOT_QUALITY_FAILURE"):
            project_existing_skill_failure_for_brain(snapshot, outcome, evidence_owner=owner)
    else:
        diagnostic = project_existing_skill_failure_for_brain(snapshot, outcome, evidence_owner=owner)
        assert any("C:/Users/private" in row.detail for row in outcome.result.trace)
        assert "C:/Users/private" not in json.dumps(diagnostic.to_dict())
        assert diagnostic.evidence["original_error_ref"] == "sha256:" + sha256(outcome.receipt.error.encode()).hexdigest()


def test_failure_proposal_requires_new_file_and_owner_evidence(tmp_path):
    path = _source(tmp_path, "parameter")
    owner = CanonicalApplicationRunService()
    outcome = owner.run(CanonicalApplicationRunRequest(path, skip_wait=True), services=_World().services())
    snapshot = load_existing_saved_skill_for_brain_edit(path, default_registry(), allowed_authoring_ids=ALLOWED)
    original = path.read_bytes()
    with pytest.raises(ValueError, match="SEPARATE_CANDIDATE"):
        edit_existing_saved_skill(snapshot, default_registry(), provider=None, goal_text="repair", locale="en-US",
            provider_id="recording", model_id="recording", failure_run=outcome, evidence_owner=owner)
    fresh_owner = CanonicalApplicationRunService()
    with pytest.raises(ValueError, match="CANONICAL_TERMINAL_REQUIRED"):
        project_existing_skill_failure_for_brain(snapshot, outcome, evidence_owner=fresh_owner)
    assert path.read_bytes() == original
