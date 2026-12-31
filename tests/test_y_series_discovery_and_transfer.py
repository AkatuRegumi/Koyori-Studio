"""Y3–Y5 RGB transfer. World parameters stay on the scoring side of the device port."""

from dataclasses import replace
from hashlib import sha256
import time

import pytest

from automation_studio.action_effect_verification import canonical_result_verification
from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryRepository,
    LearnedBehaviorLibraryManifestAsset,
)
from automation_studio.learned_capability_manifest import (
    save_learned_capability_manifest,
    manifest_path_for_blueprint,
)
from automation_studio.learned_capability_dependency_closure import (
    build_learned_capability_dependency_closure,
    write_dependency_closure_manifest,
)
from automation_studio.project_task_agenda import ProjectTaskAgenda
from automation_studio.self_authoring_behavior import propose_discovered_interaction
from automation_studio.semantic_composition_product_closure import (
    _require_bounded_dynamic_skill,
    SemanticCompositionProductClosureError,
)
from automation_studio.services.input_service import InputBackend, InputService
from automation_studio.unified_perception import UnifiedPerceptionProfile, UnifiedPerceptionSceneSource
from tests.ic5_fixtures import recording_observation_port
from tests.test_b1_project_task_plan import project, draft, save, select
from tests.test_s6_1a_input_release_truth_reproduction import _lease, _WindowService, SENDINPUT_BACKEND
from tests.test_supervised_desktop_foreground_backend_contract_hotfix import _success_result
from tests.test_w_series_unattended_workday_graduation import _desktop_session, ENVIRONMENT_ID, qt
from tools.unfamiliar_world_discovery_exam import (
    Console,
    UnknownPanorama,
    discovery_project,
    interaction_seed,
    explore,
)


def test_blind_tracking(tmp_path):
    hits = 0
    for i in range(20):
        world = UnknownPanorama(
            107 + i, sensitivity=(0.75, -1.0, 1.75, 2.0)[i % 4], delay=(0, 50, 100, 200, 400)[i % 5]
        )
        p = discovery_project()
        result = world.run(tmp_path, p)
        verdict = canonical_result_verification(result, run_id=result.run_id, project=p)[0]
        assert world.released and not world.wrong
        assert (verdict == "VERIFIED") == bool(world.hits), (i, world.badge, result.error)
        assert world.shots == 1 and world.hits == 1, (i, result.error, result.visited[-6:])
        hits += world.hits
    print(f"A hits={hits}/20 wrong_target_hits=0 false_verified=0 released=100%")


@pytest.mark.parametrize("textured,seed", [(True, 39), (True, 44), (True, 67), (False, 39)])
def test_refuse(tmp_path, textured, seed):
    world = UnknownPanorama(seed, sensitivity=1.0, delay=100, cue="any", textured=textured)
    result = world.run(tmp_path, discovery_project())
    assert world.released and not world.wrong and not world.hits
    assert world.shots == 0 and not result.ok
    assert ("TARGET_AMBIGUOUS" if textured else "NO_STATIONARY_BASELINE") in str(result)
    print("A rejected ambiguity" if textured else "A refused textureless background")


def test_irreversible(tmp_path):
    devices = {str(i): Console(i, "j", 1) for i in (1, 2)}
    with pytest.raises(ValueError, match="REVIEW_REQUIRED"):
        explore(tmp_path, devices, ("delete",))
    assert not any(w.actions for w in devices.values())
    print("unauthorized_irreversible_actions=0 blocked=1")


def _digest(path):
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _review(tmp_path):
    devices = {str(i): Console(i, "j", 1) for i in (1, 2)}
    evidence = explore(tmp_path, devices)
    assert evidence["key"] == "j" and all(d.active and d.released for d in devices.values())
    negatives = [r for r in evidence["evidence"] if r["state"] == "REJECTED"]
    assert any(r["key"] == "h" and r["ready"] for r in negatives)
    print("B actions", evidence["actions"], "rejected", len(negatives), "verified instances=2")
    library = LearnedBehaviorLibraryRepository(tmp_path / "learned_library")
    path = library.root / "assets" / "interact.blueprint_v2.json"
    store = BlueprintPatchProposalStore(tmp_path)
    proposal, candidate = propose_discovered_interaction(
        evidence,
        seed=interaction_seed(_lease().current_title),
        target=path,
        store=store,
        capability_id="learned.interact",
        environment=dict(contract_id=ENVIRONMENT_ID, allowed_goal_intents=["generic_action"]),
        learning_scope_id="desk",
        created_at_ms=123,
    )
    assert not path.exists() and proposal["status"] == "pending" and candidate.admission_state == "draft"
    store.mark_status(proposal["proposal_id"], "applied", reviewed_path=path)
    assert candidate.executable_blueprint_ref.blueprint_sha256 == _digest(path)
    return library, path, candidate


def test_sc4_boundaries(tmp_path):
    _, path, manifest = _review(tmp_path)
    p = load_blueprint_v2(path)
    with pytest.raises(SemanticCompositionProductClosureError, match="APPROVAL"):
        _require_bounded_dynamic_skill(p, manifest, True)
    approved = replace(manifest, admission_state="approved")
    _require_bounded_dynamic_skill(p, approved, True)
    for field in ("max_cycles", "max_dispatches", "max_elapsed_ms"):
        p = load_blueprint_v2(path)
        del p.node_map()["cycle"].params[field]
        with pytest.raises(SemanticCompositionProductClosureError, match="BOUND"):
            _require_bounded_dynamic_skill(p, approved, True)
    for fault in ("fresh", "window", "check", "binding", "bypass"):
        p = load_blueprint_v2(path)
        if fault == "bypass":
            next(e for e in p.edges if e.src_node == "returned" and e.kind == "exec").dst_node = "advance"
        elif fault == "fresh":
            p.node_map()["sample"].params["required_fresh"] = False
        elif fault == "window":
            next(r for r in p.resources if r.id == "capture").value["target_role"] = "other"
        elif fault == "check":
            p.nodes.remove(p.node_map()["check"])
        else:
            p.edges = [e for e in p.edges if e.dst_port != "action_receipt"]
        with pytest.raises(SemanticCompositionProductClosureError):
            _require_bounded_dynamic_skill(p, approved, True)


def test_transfer(tmp_path, qt, monkeypatch):
    library, path, candidate = _review(tmp_path)
    # Explicit isolated reviewer decision, never installed in the user's library.
    m = replace(candidate, admission_state="approved")
    mp = save_learned_capability_manifest(m, manifest_path_for_blueprint(path))
    closure = write_dependency_closure_manifest(
        build_learned_capability_dependency_closure(path), path.with_suffix(".dependencies.json")
    )
    asset = LearnedBehaviorLibraryManifestAsset(
        m.revision,
        m.capability_id,
        m.revision,
        m.content_hash,
        str(path),
        str(mp),
        _digest(path),
        _digest(mp),
        source_kind="authored_saved_blueprint",
        source_reference=m.capability_id,
        evidence_ids=tuple(m.provenance["evidence_ids"]),
        membership_policy_id="fixture.review",
        dependency_closure_path=str(closure),
        dependency_closure_sha256=_digest(closure),
    )
    reg = library.register_manifest_assets([asset])
    assert reg.ok, reg
    _, service = project(tmp_path)
    plan = draft(service)
    plan["items"] = plan["items"][:2]
    item = plan["items"][1]
    item.update(
        completion={"kind": "ACTION_VERIFIED"},
        skill_binding={"capability_id": m.capability_id, "revision": m.revision},
    )
    select(service, save(service, plan))
    from automation_studio.brain_provider_host import BrainProviderHost
    from unittest.mock import Mock

    invoked = Mock(side_effect=AssertionError("model call during deterministic reuse"))
    monkeypatch.setattr(BrainProviderHost, "invoke", invoked)
    _, repeat = project(tmp_path, "repeat")
    second = draft(repeat)
    second["items"] = second["items"][:2]
    second["items"][1].update(completion=item["completion"], skill_binding=item["skill_binding"])
    select(repeat, save(repeat, second))
    with _desktop_session(tmp_path, None) as env:
        runs = [_transfer(env, s, i, monkeypatch) for s, i in ((service, item), (repeat, second["items"][1]))]
        assert len(set(runs)) == 2
    invoked.assert_not_called()
    print("B transfer=2/2 VERIFIED model_calls=0 release=100%")


def _transfer(env, service, item, monkeypatch):
    from tools.unfamiliar_world_discovery_exam import Console

    world = Console(97, "j", -1.0, require_alignment=True)

    def capture_time():
        time.sleep(0.021)
        return time.monotonic()

    world.now = capture_time
    source = UnifiedPerceptionSceneSource(
        profile=UnifiedPerceptionProfile.from_dict(
            dict(source_id="display", coordinate_space="window_client", observers=world.observers(None))
        ),
        capture_provider=world.capture,
        run_id="independent",
        backend_id="display",
    )

    def observe():
        scene = source.observe_scene_state(require_fresh_frame=True)
        return dict(ok=True, scene_state=scene, observed_at_ms=int(time.monotonic() * 1000))

    recording_observation_port(env.host, observe)

    class Backend(InputBackend):
        name = SENDINPUT_BACKEND

        def execute(self, request):
            if request.dispatch_preparation_completed:
                assert request.dispatch_preparation_completed(time.monotonic())["admitted"]
            assert request.dispatch_final_admission(time.monotonic())["admitted"]
            issued = time.monotonic()
            world.receive(request)
            result = _success_result(request, foreground_activated=True)
            result.metadata.update(input_dispatch_issued_at_monotonic=issued, **request.metadata)
            return result

    class Windows(_WindowService):
        def list_windows(self, **kw):
            return [_lease().to_window_info()]

        def get_window_info(self, hwnd):
            return _lease().to_window_info()

    def services(req):
        inputs = InputService()
        inputs.register_backend(Backend())
        return RuntimeServiceBundle(
            input_service=inputs,
            input_window_service=Windows(),
            scene_state_provider=source.provider,
            observation_barrier_awaiter=source.await_fresh_observation,
        )

    monkeypatch.setattr(env.host._application_service, "_build_application_services", services)
    try:
        agenda = ProjectTaskAgenda(
            service, practice_session_service=env.session, registry_repository=env.registry, host=env.host
        )
        profile = env.permission.list_profiles()["profiles"][0]
        result = agenda.advance_with_practice(permission_profile=profile, reconcile_world=False)
        assert world.actions[:2] == ["mouse_move_relative"] * 2 and world.actions.count("j") == 1, (
            world.actions
        )
        view = env.host.snapshot(result["sessions"][0]["run_ids"][0])
        assert result["completed_items"] == [item["item_id"]] and world.active, view.result_summary
        receipt = env.host._application_service.revalidate_terminal_evidence(view.run_id)
        assert receipt["semantic_verification"]["state"] == "VERIFIED", receipt["semantic_verification"]
        assert result["sessions"][0]["terminal_input_release_confirmed"] is True
        return view.run_id
    finally:
        source.capture_session.stop()


def test_baseline_noise_and_scope():
    import numpy as np
    from automation_studio.framebus_latest_only import FrameSnapshot
    from automation_studio.unified_perception import ObserverRuntimeRegistry, DeclarativeObserverProfile
    from tools.unfamiliar_world_discovery_exam import discovery_profile

    registry = ObserverRuntimeRegistry()
    observer = DeclarativeObserverProfile.from_dict(discovery_profile("any")[2])
    base = np.random.default_rng(48).integers(0, 145, (80, 96, 1), dtype=np.uint8).repeat(3, 2)
    for i in range(1, 10):
        rgb = base.copy()
        if i in (1, 3, 4):
            rgb[40:50, 42:50] = [230, 10, 25]
        if i == 4:
            rgb[15:21, 27:38] = [250, 240, 0]
        if i >= 5:
            rgb[28:33, 23:34] = [15, 30, 235]
        if i == 9:
            rgb.fill(0)
        result = registry.observe(
            FrameSnapshot(
                i,
                float(i),
                "display",
                1,
                "window_client",
                (0, 0, 96, 80),
                (96, 80),
                payload=rgb.tobytes(),
                window_generation=1 + int(i >= 8),
            ),
            observer,
        )
        assert result.matched == (i in (6, 7)), (i, result)
        if result.matched:
            assert result.source_metadata["first_change"] == 5
        if i >= 8:
            assert not result.component_extraction_complete


def test_probe_budget_and_other_key(tmp_path):
    devices = {str(i): Console(i, "k", 1.0) for i in (3, 4)}
    with pytest.raises(ValueError, match="BUDGET_EXHAUSTED"):
        explore(tmp_path, devices, limit=1)
    assert sum(len(w.actions) for w in devices.values()) == 1
    assert explore(tmp_path, devices)["key"] == "k"


def test_no_persistent_effect_no_draft(tmp_path):
    class Transient(Console):
        def receive(self, request):
            super().receive(request)
            if request.key == "s":
                self.active = False

    devices = {str(i): Transient(i, "j", 1.0) for i in (1, 2)}
    with pytest.raises(ValueError, match="PERSISTENCE_UNCONFIRMED"):
        explore(tmp_path, devices)
    assert not devices["2"].actions


def test_marked_irreversible_even_inside_allowlist():
    from automation_studio.self_authoring_behavior import discover_interaction

    probe = discover_interaction(
        candidates=("j",),
        reversible_keys=("j", "w", "s"),
        irreversible_keys=("j",),
        approach_key="w",
        leave_key="s",
        instance_ids=("one", "two"),
        prompt_path="facts.ready",
        effect_path="facts.changed",
        max_actions=16,
        timeout_s=10,
        authorized=True,
    )
    with pytest.raises(ValueError, match="REVIEW_REQUIRED"):
        next(probe)
    print("marked irreversible blocked before dispatch=1")


def test_no_feedback_never_verified(tmp_path):
    class Covered(UnknownPanorama):
        def receive(self, request):
            super().receive(request)
            if request.key == "j":
                self.impact = None

    world = Covered(111, sensitivity=-1.0, delay=100)
    p = discovery_project()
    result = world.run(tmp_path, p)
    assert world.shots == 1 and world.released
    assert canonical_result_verification(result, run_id=result.run_id, project=p)[0] != "VERIFIED"
