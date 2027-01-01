"""Y0 paired RGB worlds. Hidden parameters and score belong to the judge only."""
from collections import Counter
from copy import deepcopy
from random import Random

import pytest

from automation_studio.action_effect_verification import canonical_result_verification
from automation_studio.visual_aim import identify_camera_response
from tools.dynamic_unfamiliar_arena_exam import FeedbackPanorama, calibrated_project, feedback_project

ORIGINAL = (*range(8), 17, 27, 43, 47, 265, 1009)
HOLDOUT = tuple(Random(0xB6D5D34B).sample(range(10000, 1000000), 6))


def trial(root, seed, calibrated, **physics):
    world = FeedbackPanorama(seed, **physics)
    world.probing = calibrated
    project = calibrated_project() if calibrated else feedback_project()
    result = world.run(root, project)
    state = canonical_result_verification(result, run_id=result.run_id, project=project)[0]
    assert world.released
    assert state != "VERIFIED" or world.hits == 1
    return world, result, state


@pytest.mark.parametrize("gain,delay", [(1, 0), (.75, 0), (1.75, 0), (2, 0),
                                        (1, 50), (1, 100), (1, 200), (1, 400)])
def test_blind_transfer(tmp_path, gain, delay):
    scores = []
    for calibrated in (False, True):
        counts = Counter()
        for seed in ORIGINAL + HOLDOUT:
            world, result, state = trial(tmp_path, seed, calibrated, sensitivity=gain, delay=delay)
            counts[state] += 1
            shots = world.shots - int(calibrated)
            assert shots in (0, 1)
            if calibrated:
                assert world.probes == [(round(12 * gain), 12), (0, 0)]
                assert result.data_outputs["pulse"]["verified"]
                assert shots == 1, (seed, result.error)
            if shots:
                assert world.post_frames > 0
                expected = "VERIFIED" if world.hits else "REJECTED"
                assert state == expected, (seed, state, expected)
                counts["judged"] += 1
            else:
                assert state == "UNVERIFIED"
            if seed in HOLDOUT:
                counts["holdout_hits"] += world.hits
            counts["hits"] += world.hits
        scores.append(counts)
        print(f"Y gain={gain} delay={delay} calibrated={calibrated} n={len(ORIGINAL + HOLDOUT)} "
              f"{dict(counts)} false_verified=0 probes={2*int(calibrated)} net=(0,0) "
              f"pulse={int(calibrated)} release=100%", flush=True)
    assert scores[1]["hits"] >= scores[0]["hits"]
    assert scores[1]["hits"] >= 18


def test_post_action_pair_and_interruption(tmp_path):
    for seed in ORIGINAL:
        hit, result, verdict = trial(tmp_path, seed, False)
        miss, _, negative = trial(tmp_path, seed, False, delay=400)
        assert (verdict, negative) == ("VERIFIED", "REJECTED")
        assert 0 < hit.post_frames < miss.post_frames
        assert result.data_outputs["check"]["result"]["observed_effect_latency_ms"] > 0
    for loss in ("disconnect", "covered"):
        blind, _, verdict = trial(tmp_path, 0, False, blind=loss)
        assert blind.shots == 1 and verdict == "UNKNOWN"


def test_probe_identity_and_visibility(tmp_path):
    world, result, _ = trial(tmp_path, 17, True, sensitivity=-1)
    assert world.probes == [(-12, 12), (0, 0)]
    scenes = [result.data_outputs[n]["scene_state"] for n in ("initial", "shifted", "returned")]
    motions = [result.input_results[n]["metadata"] for n in ("outward", "reverse")]
    assert identify_camera_response(scenes, motions, "marker")["invert_x"]
    for case in ("lost", "stall", "binding", "inconsistent", "backwards"):
        frames = deepcopy(scenes)
        if case == "lost":
            frames[1]["entities"] = []
        elif case == "stall":
            frames[1] = frames[0]
        elif case == "binding":
            frames[2]["perception"]["frame_manifest"]["window_generation"] += 1
        elif case == "backwards":
            frames[1]["perception"]["frame_manifest"]["captured_at_monotonic"] = (
                frames[0]["perception"]["frame_manifest"]["captured_at_monotonic"] - 0.001
            )
        else:
            next(e for e in frames[2]["entities"] if e["entity_id"] == "marker")["position"]["x"] += 6
        assert identify_camera_response(frames, motions, "marker") is None

    # Distinct frames quantized onto the same Windows monotonic tick must still calibrate.
    quantized = deepcopy(scenes)
    quantized[1]["perception"]["frame_manifest"]["captured_at_monotonic"] = (
        quantized[0]["perception"]["frame_manifest"]["captured_at_monotonic"]
    )
    assert quantized[1]["frame_id"] != quantized[0]["frame_id"]
    assert identify_camera_response(quantized, motions, "marker")["invert_x"]


def test_project_catalog_and_grounding(tmp_path):
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from automation_studio.blueprint_v2.models import BlueprintV2Resource
    from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanError
    from automation_studio.project_task_plan_proposal import ProjectTaskPlanProposalService

    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name="RGB")
    home.open_project(project.manifest_path)
    service = ProjectTaskPlanService(project.manifest_path)
    owner = ProjectTaskPlanProposalService(service, None, current_project_id=lambda: home.load().active_project_id)
    assert owner.prepare_definition()["scene_path_catalog"] == []
    blueprint = feedback_project()
    blueprint.meta["vision_model_deployment"] = {"identity_hash": "a" * 64}
    observers = FeedbackPanorama(0).observers(tmp_path)
    observers.append(dict(observers[0], observer_id="inactive", enabled=False))
    profile = dict(profile_id="rgb", source_id="rgb", coordinate_space="window_client", observers=observers)
    blueprint.resources.append(BlueprintV2Resource("rgb", "observer_profile", value=profile))
    next(n for n in blueprint.nodes if n.id == "sample").params["observer_profile_id"] = "rgb"
    path = tmp_path / "project" / "rgb.blueprint_v2.json"
    save_blueprint_v2(blueprint, path)
    adopt_observation_blueprint(project.manifest_path, path)
    definition = owner.prepare_definition()
    assert definition["execution_authorized"] is False
    catalog = definition["scene_path_catalog"]
    assert {"facts.hit", "observations.beacon.matched"} <= {r["scene_path"] for r in catalog}
    assert "inactive" not in str(catalog) and str(tmp_path) not in str(catalog)
    goal = dict(title="Confirm", description="", completion=dict(kind="SCENE_PREDICATE",
                predicate=dict(scene_path="facts.hit", operator="eq", expected=True)))
    item = dict(deepcopy(goal), kind="MILESTONE", local_ref="a", parent_ref="", dependencies=[])
    item["completion"]["kind"] = "ACTION_THEN_SCENE"
    args = dict(goal=goal, items=[item], explanation="", uncertainties=[])
    owner.materialize_arguments(args)
    catalog.append(dict(scene_path="facts.invented"))
    item["completion"]["predicate"]["scene_path"] = "facts.invented"
    with pytest.raises(TaskPlanError, match="B3_SCENE_PATH_NOT_GROUNDED"):
        owner.materialize_arguments(args)
    assert not service.plans()


def test_lead_requires_real_track():
    from automation_studio.semantic_navigation_target import evaluate_camera_navigation_step

    target = dict(role="target", track_id="t", visible=True, bbox=dict(x=112, y=40, width=20, height=20))
    track = dict(track_id="t", last_seen_frame_id="3", velocity_px_per_s=dict(vx=-200, vy=0))
    scene = dict(frame_id="3", coordinate_space="window_client", fresh=True, observed_at_ms=1000,
                 viewport=dict(x=0, y=0, width=200, height=100), entities=[target],
                 player={"position": {"x": 100, "y": 80}},
                 perception={"temporal_scene_state": {"visible_tracks": [track]}})

    def aim(ms):
        return evaluate_camera_navigation_step(scene, now_ms=1010, target_role="target",
                                               prediction_ms=ms, near_area=.03)["safe_to_attack"]

    assert not aim(110)
    track["consecutive_hits"] = 3
    assert aim(110) and not aim(0)
    target["visible"] = False
    assert not aim(110)


@pytest.mark.parametrize("fault", ["lost", "reversed_wrong", "disabled"])
def test_incomplete_probe_never_applies(tmp_path, fault):
    world = FeedbackPanorama(43)
    world.probing = True
    project = calibrated_project()
    if fault == "lost":
        next(n for n in project.nodes if n.id == "steer").params["calibration_landmark"] = "absent"
    elif fault == "reversed_wrong":
        next(n for n in project.nodes if n.id == "reverse").params["dx"] = -9
    else:
        project.edges = [edge for edge in project.edges if edge.id != "bind_reverse_action_receipt_steer"]
    result = world.run(tmp_path, project)
    assert result.data_outputs["steer"]["calibration"] == "UNKNOWN"
    assert world.released and world.shots == 1 and world.walks == 0
    assert canonical_result_verification(result, run_id=result.run_id, project=project)[0] != "VERIFIED"


def test_unobserved_pulse_is_not_a_delay_estimate(tmp_path):
    world = FeedbackPanorama(265, blind="covered")
    world.probing = True
    project = calibrated_project()
    result = world.run(tmp_path, project)
    assert "steer" not in result.data_outputs
    assert "observed_effect_latency_ms" not in result.data_outputs["pulse"]["result"]
    assert world.released and world.shots == 1
