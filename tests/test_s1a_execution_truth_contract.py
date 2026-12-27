"""S1-A source-verdict regressions: saved graphs, canonical admission, no live IO."""
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge as Edge,
    BlueprintV2Node as Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import runner


def saved(tmp_path, nodes, edges=(), *, settings=None):
    project = BlueprintV2Project(
        name="S1-A isolated execution contract",
        entry_node=nodes[0].id,
        nodes=nodes,
        edges=list(edges),
        settings={"dry_run": True, "real_input": False, **(settings or {})},
    )
    path = tmp_path / "scenario.blueprint_v2.json"
    save_blueprint_v2(project, path)
    compile_saved_blueprint_product(path)
    return path


def product(path: Path, **options):
    outcome = run_canonical_product(
        CanonicalProductRunRequest(path, max_steps=20, skip_wait=True, **options)
    )
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    if outcome.result is not None:
        assert outcome.result.input_results == {}
    return outcome


@pytest.mark.parametrize("spec", ["core.start", "core.log"])
def test_optional_success_outlet_is_a_legal_leaf(tmp_path, spec):
    port = next(p for p in default_registry().get(spec).outputs if p.name == "success")
    assert not port.required
    outcome = product(saved(tmp_path, [Node("leaf", spec)]))
    assert outcome.receipt.ok and outcome.result.ok
    assert outcome.result.visited == ["leaf"]


@pytest.mark.parametrize("condition", [False, True])
def test_optional_branch_exit_and_explicit_failure_are_distinct(tmp_path, condition):
    path = saved(
        tmp_path,
        [Node("branch", "logic.branch", params={"default_condition": condition}),
         Node("rejected", "core.fail", params={"reason": "explicit fixture rejection"})],
        [Edge("reject_true", "exec", "branch", "true", "rejected", "exec_in")],
    )
    outcome = product(path)
    assert outcome.receipt.ok is (not condition)
    if condition:
        assert outcome.result.visited == ["branch", "rejected"]
        assert "explicit fixture rejection" in outcome.receipt.error
    else:
        assert outcome.result.visited == ["branch"]


@pytest.mark.parametrize("spec,port", [
    ("data.collection_info", "collection"), ("data.parse_scalar", "value"),
])
def test_missing_required_data_does_not_turn_into_success(tmp_path, spec, port):
    assert next(p for p in default_registry().get(spec).inputs if p.name == port).required
    outcome = product(saved(tmp_path, [Node("consumer", spec)]))
    assert outcome.receipt.runner_started
    assert not outcome.result.ok and not outcome.receipt.ok
    assert "node outcome failure at consumer" in outcome.receipt.error


@pytest.mark.parametrize("values", [[], ["first", "second", "third"]])
def test_connected_required_collection_finishes_at_a_normal_leaf(tmp_path, values):
    path = saved(
        tmp_path,
        [Node("value", "data.literal", params={"value": values}),
         Node("info", "data.collection_info"), Node("done", "core.log")],
        [Edge("next", "exec", "value", "success", "info", "exec_in"),
         Edge("value_info", "data", "value", "value", "info", "collection"),
         Edge("done", "exec", "info", "success", "done", "exec_in")],
    )
    outcome = product(path)
    assert outcome.receipt.ok
    assert outcome.result.visited == ["value", "info", "done"]
    assert outcome.result.data_outputs["info"]["length"] == len(values)


def reject_mock(*args, **kwargs):
    pytest.fail("canonical live-perception product reached _mock_probe")


def test_real_template_without_capture_capability_fails_before_runner(tmp_path, monkeypatch):
    class UnavailableCapture:
        import_error = "isolated fixture capture intentionally unavailable"

        def is_available(self):
            return False

        def capture_frame(self, **kwargs):
            pytest.fail("unavailable capture must not be read")

    from automation_studio.runtime_plan import headless_screen_capture
    monkeypatch.setattr(headless_screen_capture, "ScreenMssHeadlessCaptureProvider", UnavailableCapture)
    monkeypatch.setattr(runner, "_mock_probe", reject_mock)
    outcome = product(saved(tmp_path, [Node("probe", "vision.template_match")],
                            settings={"real_perception": True}))
    assert not outcome.receipt.ok and not outcome.receipt.runner_started
    assert outcome.receipt.phase == "materialization"
    assert "CANONICAL_LIVE_TEMPLATE_CAPTURE_UNAVAILABLE" in outcome.receipt.error


@pytest.mark.parametrize("spec", ["vision.color_match", "watcher.color_match"])
@pytest.mark.parametrize("color,point", [((220, 35, 180), (40, 24)), ((30, 190, 75), (107, 51))])
@pytest.mark.parametrize("present", [True, False])
def test_real_mode_uses_pixel_executor_instead_of_mock(
    tmp_path, monkeypatch, spec, color, point, present,
):
    # Existing product tests supply a bounded RGB capture fixture with explicit
    # synthetic provenance; this proves software routing, not Windows capture.
    from test_classic_vision_product_reachability import Pixels, execute, project
    monkeypatch.setattr(runner, "_mock_probe", reject_mock)
    pixels = Pixels(color=color, point=point, hit_at=1 if present else 999)
    outcome = execute(tmp_path, pixels, project(spec, real=True, color=color, point=point))
    assert outcome.receipt.runner_started and outcome.receipt.unique_runner
    assert outcome.receipt.ok is present
    recognition = outcome.result.recognition_results["probe"]
    assert recognition["matched"] is present
    assert recognition["evidence_origin"] == "synthetic"
    assert pixels.calls > 0 and pixels.closed
    assert outcome.result.input_results == {}


def test_self_check_keeps_its_explicit_simulation_semantics(tmp_path):
    path = saved(tmp_path, [Node("probe", "vision.template_match", params={"mock_hit": False})],
                 settings={"real_perception": True})
    outcome = product(path, self_check=True)
    assert outcome.receipt.ok
    recognition = outcome.result.recognition_results["probe"]
    assert recognition["forced_success_by_self_check"] is True
    assert recognition["evidence_origin"] != "real_capture"
    assert "self_check" in outcome.result.mode
