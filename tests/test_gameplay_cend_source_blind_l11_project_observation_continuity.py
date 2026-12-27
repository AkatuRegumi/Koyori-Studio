from __future__ import annotations

import inspect
from pathlib import Path
import shutil

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint
from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore
from automation_studio.koyori_project_context import (
    KoyoriProjectContextStore,
    ROLE_OBSERVATION_BLUEPRINT,
)
from automation_studio.koyori_project_manifest import create_koyori_project_manifest
from automation_studio.nodes.builtin import default_registry
from automation_studio.project_editing_identity import (
    assign_new_project_editing_identity,
    project_uid,
)
from support.source_contracts import call_names, function_calling


ROOT = Path(__file__).resolve().parents[1]


def test_l11_meter_derivative_has_distinct_project_identity_and_can_replace_project_observation(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="L11 Observation Project",
        project_id_factory=lambda: "kproj_" + "b" * 32,
    )
    KoyoriProjectAssetIndexStore(manifest).create()
    KoyoriProjectContextStore(manifest).create()

    source = root / "Assets" / "Observation" / "base.blueprint_v2.json"
    source.parent.mkdir(parents=True, exist_ok=True)
    template = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    project = load_blueprint_v2(template)
    assign_new_project_editing_identity(
        project,
        uid_factory=lambda: "1" * 32,
    )
    save_blueprint_v2(project, source)

    first = adopt_observation_blueprint(
        manifest.manifest_path,
        source,
        replace_selection=True,
    )

    service = GameplayIOProfileService(
        project_root=root,
        node_registry=default_registry(),
    )
    authored = service.author_meter_observation_profile(
        provider_id="wgc_window",
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=12,
        sample_region={"x": 100, "y": 40, "width": 320, "height": 18},
        source_blueprint_path=source,
    )
    target = Path(authored["blueprint_path"])
    target_project = load_blueprint_v2(target)

    assert project_uid(project) == "1" * 32
    assert project_uid(target_project)
    assert project_uid(target_project) != project_uid(project)

    second = adopt_observation_blueprint(
        manifest.manifest_path,
        target,
        replace_selection=True,
    )
    selected = KoyoriProjectContextStore(manifest).resolve_selection(
        ROLE_OBSERVATION_BLUEPRINT
    )

    assert first.asset_id != second.asset_id
    assert second.selection_changed is True
    assert Path(selected.resolved_path).resolve() == target.resolve()


def test_l11_canvas_observation_authoring_replaces_project_selection_and_refreshes_guide() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert "adopt_observation_blueprint(" in source
    assert "replace_selection=True" in source
    assert "_reload_project_context_defaults_from_disk()" in source
    assert "project_observation_adoption" in source
    # Project-backed edits now update a Layer rather than replace the Base graph.
    # Verify both formal product delegates, not an obsolete button caption.
    meter = function_calling(source, "commit_frozen_region_meter_layer_authoring")
    template = function_calling(source, "commit_frozen_region_patch_template_layer_authoring")
    assert "commit_frozen_region_meter_authoring" in call_names(meter)
    assert "commit_frozen_region_patch_template_authoring" in call_names(template)

    configure_start = source.index("def configure_observation()")
    start_trial = source.index("def start_trial()", configure_start)
    configure_source = source[configure_start:start_trial]
    assert "controller.configure_observation(" in configure_source
    assert "refresh_product_facts()" in configure_source
