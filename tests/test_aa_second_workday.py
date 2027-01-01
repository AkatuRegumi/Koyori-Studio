"""Second workday: only RGB and native input ports are isolated."""
import json
import os
import subprocess
import sys
import time
from hashlib import sha256

from PySide6.QtWidgets import QApplication
from pathlib import Path

import pytest

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.project_task_plan import ProjectTaskPlanService
from tests.test_z_series_causal_discovery_graduation import (
    Box, WorkdayDesktop, _desktop_session, _predicate, _teach, _agenda_terminal,
    project, draft, save, select,
)


def submit(env, qt, **kwargs):
    api = env.controller
    approved = api.start_practice_task_agenda(plan=env.panel.coordinator.definition,
        profile=env.panel.permission.currentData(), operator_confirmed_real_input=True, **kwargs)
    assert approved["accepted"]
    return _agenda_terminal(qt, env)


def learn(root, env, desk, qt, gap=None):
    gap = gap or submit(env, qt)
    request = gap["exploration_request"]
    assert request and not request["execution_authorized"] and not desk.history, gap
    result = submit(env, qt, confirmed_reversible_experiment=request)
    assert result["proposal_id"] and result["terminal_input_release_confirmed"], result
    store = BlueprintPatchProposalStore(root / "home")
    proposal = store.get_proposal(result["proposal_id"])
    path = Path(proposal["blueprint_path"])
    export, = proposal["blueprint_payload"]["project_capability_exports"]
    assert export["metadata"]["rejected_run"] == request["rejected_run"]
    assert export["metadata"]["replaces"] == request["excluded_paths"]
    assert not path.exists() and proposal["status"] == "pending"
    store.mark_status(proposal["proposal_id"], "applied", reviewed_path=path)
    desk.reset()
    run = env.host.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode="live_auto", operator_confirmed_real_input=True,
        emergency_stop_armed=True, human_takeover_priority=True))
    ev = env.host.revalidate_terminal_evidence(run.run_id)
    assert ev["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] is True
    assert ev["semantic_verification"]["state"] == "VERIFIED", (run.receipt.error, ev["semantic_verification"], desk.history)
    assert desk.history == [desk.a, desk.b] and "beacon" in desk.lights
    cid = proposal["blueprint_payload"]["project_capability_exports"][0]["capability_id"]
    candidate = env.controller.prepare_saved_run_review(run_id=run.run_id, capability_id=cid)
    review = env.controller.approve_saved_run_review(candidate_id=candidate["candidate_id"],
        expected_candidate_hash=candidate["candidate_hash"], review_ref="explicit-" + run.run_id,
        human_review_confirmed=True)
    assert review["dependency_count"] == 1
    assert review["ok"] and Path(review["dependency_closure_path"]).is_file()
    return review


@pytest.mark.parametrize("seed", [8005, 3021, 7093, 4317, 9409])
def test_three_days(tmp_path, seed):
    for day in (1, 2, 3):
        subprocess.run([sys.executable, "-B", "-m", "tests.test_aa_second_workday",
                        str(tmp_path), str(seed), str(day)], check=True, timeout=180)
    print((tmp_path / "score.json").read_text(encoding="utf8"))


def make_observer(root):
    from PIL import Image
    from automation_studio.learned_capability_composition import propose_environment_observation_blueprint
    template = root / "lit.png"
    sample = WorkdayDesktop()
    sample.lights.add(next(iter(sample.labels)))
    Image.fromarray(sample.frame()[:, :20]).save(template)
    path = root / "lamp.blueprint_v2.json"
    store = BlueprintPatchProposalStore(root / "home")
    proposal = propose_environment_observation_blueprint(path, store, name="Lamp", window_title="Workday",
        signals=[dict(kind="template_present", scene_path="ui.beacon.active", template_path=str(template))])
    store.mark_status(proposal["proposal_id"], "applied", reviewed_path=path)


def first_day(tmp_path, qt, seed):
    make_observer(tmp_path)
    desk = Box(seed)
    for slot in desk.keys:
        _teach(tmp_path, desk, slot)
    _, svc = project(tmp_path)
    p = draft(svc, "点亮指示灯")
    p["items"] = p["items"][:2]
    p["items"][1].update(title="点亮指示灯", completion={"kind":"SCENE_PREDICATE", "predicate":_predicate("beacon")})
    select(svc, save(svc, p))
    desk.reset()
    with _desktop_session(tmp_path, desk, max_actions=86, live_review=True) as env:
        start = time.perf_counter()
        review = learn(tmp_path, env, desk, qt)

    bind(tmp_path, review)
    duration = time.perf_counter() - start
    for i in range(10):
        _teach(tmp_path, WorkdayDesktop(), "filter_00", identifier=f"desk.extra_{i:02}")
    with _desktop_session(tmp_path, desk, live_review=True) as env:
        ids = [r["capability_id"] for r in env.registry.synchronize()["entries"]]
        assert len(set(ids)) >= 17
        permit(env, ids)
    return dict(seed=seed, day1_s=duration, review=review, hashes=identity(review))


def identity(review):
    return [sha256(Path(review[k]).read_bytes()).hexdigest()
            for k in ("library_blueprint_path", "dependency_closure_path")]


class Rearranged(Box):
    def __init__(self, seed):
        super().__init__(seed)
        names = list(self.labels)
        self.labels = {k:self.labels[k] for k in names[1:] + names[:1]}

    def frame(self):
        image = super().frame()
        image[:, :, 2] = 181
        return image


def exam(tmp_path, seed, day):
    qt = QApplication.instance() or QApplication([])
    record = tmp_path / "exam.json"
    if day == 1:
        record.write_text(json.dumps(first_day(tmp_path, qt, seed)), encoding="utf8")
        return
    data = json.loads(record.read_text(encoding="utf8"))
    review = data["review"]
    assert identity(review) == data["hashes"]
    desk = Rearranged(seed)
    if day == 2:
        calls = []
        def forbidden(*args, **kwargs):
            calls.append(True)
            raise AssertionError("unexpected model call")
        with pytest.MonkeyPatch.context() as spy:
            for path in ("brain_provider_host.BrainProviderHost.invoke",
                         "goal_model_provider_host.BoundedGoalModelProviderHost.invoke_bounded",
                         "resident_consultation.ResidentConsultationProviderHost.invoke"):
                spy.setattr("automation_studio." + path, forbidden)
            spy.setattr("automation_studio.self_authoring_behavior.discover_interaction", forbidden)
            elapsed = replay(tmp_path, qt, desk, True, cold=True)
            assert not calls
        score = dict(seed=seed, day1_s=data["day1_s"], day2_s=elapsed, presses=len(desk.history),
                     model_calls=len(calls), manual_break_even_s=elapsed,
                     two_day_break_even_per_day_s=(data["day1_s"] + elapsed) / 2)
        # Sensitivity analysis only. No simulated click is a human timing measurement.
        score["estimated_net_s"] = {
            str(seconds): dict(day2=seconds-elapsed, both=2*seconds-data["day1_s"]-elapsed)
            for seconds in (0.5, 1, 5)}
        if os.getenv("AA_MANUAL_SECONDS"):
            baseline = float(os.environ["AA_MANUAL_SECONDS"])
            score.update(manual_s=baseline, day2_net_s=baseline-elapsed,
                         two_day_net_s=2*baseline-data["day1_s"]-elapsed)
        (tmp_path / "score.json").write_text(json.dumps(score), encoding="utf8")
        with _desktop_session(tmp_path, desk, live_review=True) as env:
            permit(env, [r["capability_id"] for r in env.registry.synchronize()["entries"]
                         if not r["capability_id"].startswith("desk.extra_")])
        return
    # A new task occurrence still pins the old reviewed version.
    bind(tmp_path, review)
    desk.a, desk.b = desk.b, desk.a
    revised = replay(tmp_path, qt, desk, False)
    assert revised["capability_id"] == review["capability_id"]
    assert revised["learned_capability_revision"] != review["learned_capability_revision"]
    assert identity(review) == data["hashes"]
    bind(tmp_path, revised)
    replay(tmp_path, qt, desk, True)
    with _desktop_session(tmp_path, desk, live_review=True) as env:
        library = env.registry.library_repository
        rows = env.registry.synchronize()["entries"]
        assert {r["revision"] for r in rows if r["capability_id"] == review["capability_id"]} == {
            review["learned_capability_revision"], revised["learned_capability_revision"]}
        assert library.revoke_membership(capability_id=review["capability_id"],
            learned_capability_revision=review["learned_capability_revision"],
            expected_content_hash=review["learned_capability_content_hash"],
            expected_library_revision=library.peek_metadata()["revision"],
            human_confirmed=True, reason="superseded")["changed"]
    assert identity(review) == data["hashes"]


def bind(root, review):
    service = ProjectTaskPlanService(root / "desktop" / "koyori.project.json")
    p = service.selected().payload
    item = p["items"][1]
    item["completion"]["kind"] = "ACTION_THEN_SCENE"
    item["skill_binding"] = dict(capability_id=review["capability_id"],
                                 revision=review["learned_capability_revision"])
    select(service, save(service, p))


def permit(env, ids):
    profile = env.permission.list_profiles()["profiles"][0]
    env.permission.upsert_profile(dict(profile, capability_ids=ids, content_hash=""),
                                  expected_profile_revision=profile["profile_revision"])


def replay(root, qt, desk, success, *, cold=False):
    desk.reset()
    with _desktop_session(root, desk, live_review=True) as env:
        if cold:
            ids = env.panel.permission.currentData()["capability_ids"]
            assert len([cid for cid in ids if cid.startswith("desk.extra_")]) == 10
        start = time.perf_counter()
        outcome = submit(env, qt)
        elapsed = time.perf_counter() - start
        assert env.calls == [False, True] * 2, outcome["stop_reason"]
        assert len(desk.history) == 2, (desk.history, outcome["stop_reason"], outcome["sessions"])
        assert outcome["terminal_input_release_confirmed"] is True
        assert outcome["projection"]["all_subtasks_verified"] is success, outcome
        assert ("beacon" in desk.lights) is success
        session, = outcome["sessions"]
        rid, = session["run_ids"]
        ev = env.host.revalidate_terminal_evidence(rid)
        assert ev["semantic_verification"]["state"] == ("VERIFIED" if success else "REJECTED")
        if not success:
            assert outcome["exploration_request"]["rejected_run"] == rid, outcome
            desk.reset()
            return learn(root, env, desk, qt, outcome)
        assert not outcome["exploration_request"] and desk.history == [desk.a, desk.b]
        return elapsed


def test_one_remaining_action_cannot_start_two_press_sequence(tmp_path):
    qt = QApplication.instance() or QApplication([])
    first_day(tmp_path, qt, 8005)
    desk = Rearranged(8005)
    with _desktop_session(tmp_path, desk, live_review=True) as env:
        profile = env.permission.list_profiles()["profiles"][0]
        env.permission.upsert_profile(dict(profile, budget=dict(profile["budget"], max_actions=1), content_hash=""),
                                      expected_profile_revision=profile["profile_revision"])
    with _desktop_session(tmp_path, desk, live_review=True) as env:
        result = submit(env, qt)
        assert "ACTION_BUDGET_EXHAUSTED" in result["stop_reason"]
        assert not env.calls and not result["exploration_request"]


if __name__ == "__main__":
    exam(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
