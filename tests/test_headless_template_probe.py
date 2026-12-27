from __future__ import annotations

import cv2
import pytest
from PIL import Image

from automation_studio.blueprint_v2 import make_template_match_binding_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_template_probe import (
    HEADLESS_TEMPLATE_PROBE_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
    build_synthetic_headless_template_probe,
    check_headless_template_probe_payload,
    match_template_on_headless_frame,
)
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements


@pytest.mark.parametrize(("mode", "fill"), [("L", 255), ("RGB", (180, 70, 20))])
def test_uniform_template_produces_no_match_or_coordinates(tmp_path, monkeypatch, mode, fill):
    path = tmp_path / "uniform.png"
    Image.new(mode, (8, 6), fill).save(path)
    image = Image.new("RGB", (32, 24), (5, 40, 80))
    image.putpixel((5, 5), (20, 30, 40))
    frame = FrameSnapshot(32, 24, pixel_format="RGB", data=image.tobytes())

    def unexpected_match(*_args):
        pytest.fail("A uniform template must never reach normalized correlation")

    monkeypatch.setattr(cv2, "matchTemplate", unexpected_match)
    result = match_template_on_headless_frame(frame=frame, template_path=path, threshold=0.0)
    assert not result.matched and result.score == 0.0
    assert result.recognition_result["reason"] == "TEMPLATE_UNIFORM_OR_LOW_VARIANCE"
    assert result.recognition_result["ambiguous_candidate_count"] == 0
    assert result.center is None and not result.box
    assert not result.recognition_result["point"]


def test_synthetic_headless_template_probe_matches(tmp_path):
    payload = build_synthetic_headless_template_probe(output_dir=tmp_path)
    assert payload["schema_version"] == HEADLESS_TEMPLATE_PROBE_SCHEMA
    assert payload["prototype"] == TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE
    assert payload["ok"] is True
    assert payload["matched"] is True
    assert float(payload["score"]) >= 0.99
    assert not check_headless_template_probe_payload(payload)
    assert (tmp_path / "headless_template_probe.json").exists()
    assert (tmp_path / "headless_template_probe.txt").exists()


def test_template_match_audit_marks_headless_probe_candidate():
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True)
    capture = audit["capture_provider_audit"]
    assert audit["worker_eligible"] is False
    assert audit["headless_template_probe_prototype"] == TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE
    assert capture["headless_template_probe_candidate_nodes"]
    assert capture["headless_template_probe_candidate_count"] >= 1
    provider_item = capture["provider_items"][0]
    assert provider_item["headless_template_probe_candidate"] is True
    assert provider_item["headless_template_probe_prototype"] == TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE
