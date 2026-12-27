from __future__ import annotations

from pathlib import Path

from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.nodes.builtin import default_registry


ROOT = Path(__file__).resolve().parents[1]


def test_external_project_vision_authoring_uses_product_template_root(tmp_path: Path) -> None:
    project_root = tmp_path / "consumer_project"
    project_root.mkdir()

    # The consumer Project intentionally has no examples/ tree. Product-owned
    # templates stay in the Koyori source root while authored outputs belong to
    # the Project.
    assert not (project_root / "examples").exists()
    assert (
        ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    ).is_file()

    service = GameplayIOProfileService(
        project_root=project_root,
        template_root=ROOT,
        node_registry=default_registry(),
    )
    result = service.author_observation_profile(provider_id="wgc_window")

    output = Path(str(result["blueprint_path"]))
    assert output.is_file()
    assert output.is_relative_to(project_root.resolve())
    assert "generated_blueprints" in output.parts
    assert not (project_root / "examples").exists()


def test_vision_surface_separates_project_output_root_from_koyori_template_root(tmp_path: Path) -> None:
    source = (
        ROOT / "automation_studio" / "training_models_product_surface.py"
    ).read_text(encoding="utf-8")

    anchor = source.index("author_or_reuse_primary_wgc_observation_blueprint(")
    call = source[anchor : anchor + 1000]
    assert "project_root=project_asset_root" in call
    assert "template_root=product_root" in call

    # Verify product behavior, not an obsolete source-code expression:
    # the desktop template is product-owned and the output is Project-owned.
    project_root = tmp_path / "consumer_project"
    project_root.mkdir()
    assert not (project_root / "examples").exists()
    assert (
        ROOT / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"
    ).is_file()
    service = GameplayIOProfileService(
        project_root=project_root,
        template_root=ROOT,
        node_registry=default_registry(),
    )
    result = service.author_observation_profile(
        provider_id="mss_virtual_desktop", source_kind="virtual_desktop"
    )
    output = Path(result["blueprint_path"])
    assert output.is_file() and output.is_relative_to(project_root.resolve())
    assert result["provider_id"] == "mss_virtual_desktop"
    assert not (project_root / "examples").exists()
    from automation_studio.blueprint_v2 import load_blueprint_v2
    authored = load_blueprint_v2(output)
    sources = [r for r in authored.resources if r.resource_type == "capture_source"]
    assert len(sources) == 1
    assert sources[0].value["source_kind"] == "virtual_desktop"
    assert sources[0].value["coordinate_space"] == "screen"
