"""Read-only map invariants; fixtures never run a product service."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dev_harness.ast_index import discover_audit_sources, read_python_tree
from dev_harness.capability_map import (
    DEFAULT_OUTPUT, FIELD_ISSUES, LEDGER, SCHEMA, SourceFacts,
    _canonical_nodespec_catalog, build_capability_map, compare_maps, write_capability_map,
)
from dev_harness.capability_map_view import render_html


def put(root: Path, path: str, text: str) -> Path:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


@pytest.fixture(params=["independent_project_a", "independent_project_b"])
def source_tree(tmp_path, request):
    root = tmp_path / request.param
    root.mkdir()
    put(root, "automation_studio/base.py", "VALUE = 1\nclass Owner:\n    def inspect(self):\n        return VALUE\n")
    put(root, "automation_studio/surface.py", "from .base import Owner\nimport missing_external\ndef open_view():\n    return Owner()\n")
    put(root, "provider_workers/model.py", "from automation_studio.base import Owner\n")
    put(root, "tests/test_surface.py", "def test_not_a_pass_receipt():\n    assert False\n")
    put(root, LEDGER, "| ID | 状态 | Owner | 剩余 |\n| P0-02a | OPEN / BLOCKING | Owner | instance evidence UNKNOWN |\nRun fixture-run unique_runner=true\n")
    put(root, FIELD_ISSUES, "| CEND-07 | UX_FRICTION | fixture |\n")
    annotations = {"features": [
        {"id": "product.base", "domain": "Observation", "title": "Base", "sources": ["automation_studio/base.py"],
         "entries": [{"path": "automation_studio/base.py", "symbol": "Owner"}],
         "owners": [{"path": "automation_studio/base.py", "symbol": "Owner"}], "p0": ["P0-02a"]},
        {"id": "product.view", "domain": "Project", "title": "View", "sources": ["automation_studio/surface.py"],
         "entries": [{"path": "automation_studio/surface.py", "symbol": "open_view"}],
         "owners": [{"path": "automation_studio/base.py", "symbol": "Owner"}],
         "user_entries": [{"path": "automation_studio/surface.py", "symbol": "open_view"}],
         "tests": ["tests/test_surface.py"], "depends_on": ["product.base"], "p0": ["P0-02a"],
         "evidence": [{"markers": ["fixture-run", "unique_runner=true"]}], "issues": ["CEND-07"]}],
        "recorded_runtime_relations": [{"from": "product.view", "to": "product.base", "scope": "single fixture receipt reference only",
                                        "markers": ["fixture-run", "unique_runner=true"]}]}
    return root, annotations


def test_virtualenv_markers_and_pytest_history_are_not_source_candidates(tmp_path):
    from dev_harness.ast_index import discover_audit_sources
    env = tmp_path / ".venv-training"
    env.mkdir()
    (env / "pyvenv.cfg").write_text("home = isolated-python\n", encoding="utf8")
    (env / "private_package.py").write_text("private = True\n", encoding="utf8")
    history = tmp_path / "pytest-of-user" / "pytest-13"
    history.mkdir(parents=True)
    (history / "invalid.blueprint_v2.json").write_text("intentional old invalid fixture", encoding="utf8")
    (tmp_path / "real_source.py").write_text("def retained(): pass\n", encoding="utf8")
    candidates, excluded = discover_audit_sources(tmp_path)
    assert [p.relative_to(tmp_path).as_posix() for p in candidates] == ["real_source.py"]
    assert {row["path"] for row in excluded} >= {".venv-training", "pytest-of-user"}
    assert (env / "private_package.py").exists() and (history / "invalid.blueprint_v2.json").exists()


def test_current_tree_inventory_imports_symbols_and_native_boundaries(source_tree):
    root, annotations = source_tree
    put(root, "native/host/capture.cpp", "void capture();")
    put(root, "native/host/bin/private.cpp", "excluded")
    put(root, "generated_blueprints/private.py", "raise RuntimeError()")
    put(root, "automation_studio/unclassified.py", "PUBLIC: int = 1\n")
    put(root, "automation_studio/bad.py", "def broken(\n")
    put(root, "note.unknown", "outside suffix policy")
    index, graph = build_capability_map(root, annotations=annotations)
    files = {r["path"]: r for r in index["files"]}
    assert "provider_workers/model.py" in files
    assert "generated_blueprints/private.py" not in files
    assert "native/host/bin/private.cpp" not in files
    public_ids = files["automation_studio/base.py"]["symbols"]
    assert any(s["name"] == "VALUE" and s["id"] in public_ids for s in files["automation_studio/base.py"]["definitions"])
    assert any(s["qualified_name"] == "Owner.inspect" and s["id"] in public_ids for s in files["automation_studio/base.py"]["definitions"])
    assert graph["coverage"]["failures"][0]["path"] == "automation_studio/bad.py"
    assert "native/host/capture.cpp" in graph["coverage"]["non_python_ast_uncovered"]
    assert "automation_studio/unclassified.py" in graph["coverage"]["unclassified_product_files"]
    assert any(e["kind"] == "static_import" and e["to"] == "file:automation_studio/base.py" for e in graph["edges"])
    assert any(s["name"] == "Owner" and s["kind"] == "import_binding" for s in files["automation_studio/surface.py"]["definitions"])
    assert any(r["reason"] == "EXTERNAL_IMPORT_NOT_INDEXED" for r in index["unresolved_imports"])
    assert any(r.get("suffix_counts", {}).get(".unknown") == 1 for r in index["coverage"]["excluded_ranges"])
    assert index["declared_catalog"]["status"] == "NOT_EVALUATED_FOR_FOREIGN_TREE"
    assert not graph["coverage"]["complete_runtime_coverage_claimed"]


def test_no_scanned_code_is_imported_and_no_state_is_promoted(source_tree):
    root, annotations = source_tree
    marker = root / "should_not_exist"
    put(root, "automation_studio/side_effect.py", f"from pathlib import Path\nPath({str(marker)!r}).write_text('BAD')\n")
    index, graph = build_capability_map(root, annotations=annotations)
    assert not marker.exists()
    view = next(f for f in graph["features"] if f["id"] == "product.view")
    assert view["states"]["tests"] == "TEST_SOURCE_REFERENCED_NOT_RERUN"
    assert view["states"]["real_machine"] == "DOCUMENTED_REFERENCE_ONLY"
    assert view["states"]["closure"] == "EXTERNAL_LEDGER_ONLY"
    assert view["authority_status"][0]["raw_status"] == "OPEN / BLOCKING"
    assert "UNKNOWN" in view["authority_status"][0]["remaining_scope"]
    assert any(e["current_worktree_revalidated"] is False for e in graph["edges"] if e["kind"] == "recorded_product_runtime_relation")
    assert graph["authority"]["runtime_started"] is False
    assert index["files"]


def test_repeated_generation_is_byte_identical_and_excludes_itself(source_tree):
    root, annotations = source_tree
    output = root / DEFAULT_OUTPUT
    write_capability_map(root, output, annotations=annotations)
    before = {p.name: p.read_bytes() for p in output.iterdir()}
    write_capability_map(root, output, annotations=annotations)
    after = {p.name: p.read_bytes() for p in output.iterdir()}
    assert before == after
    index = json.loads(after["source_index.json"])
    assert not any(r["path"].startswith(DEFAULT_OUTPUT + "/") for r in index["files"])
    assert b"observed_at" not in after["capability_graph.json"]
    assert str(root).encode() not in after["capability_graph.json"]


def test_changed_and_deleted_source_affects_reverse_imports_and_stable_feature_ids(source_tree):
    root, annotations = source_tree
    _, before = build_capability_map(root, annotations=annotations)
    put(root, "automation_studio/base.py", "VALUE = 2\nclass Owner:\n    pass\n")
    _, after = build_capability_map(root, annotations=annotations)
    impact = compare_maps(before, after)
    assert impact["changed_inputs"] == ["automation_studio/base.py"]
    assert set(impact["affected_features"]) == {"product.base", "product.view"}
    assert "provider_workers/model.py" in impact["affected_files"]
    assert [f["id"] for f in before["features"]] == [f["id"] for f in after["features"]]
    (root / "automation_studio/base.py").unlink()  # This is an isolated pytest fixture only.
    _, deleted = build_capability_map(root, annotations=annotations)
    assert compare_maps(after, deleted)["deleted_inputs"] == ["automation_studio/base.py"]


def test_saved_map_comparison_produces_potential_impact_and_explicit_open_path(source_tree):
    root, annotations = source_tree
    output = root / DEFAULT_OUTPUT
    write_capability_map(root, output, annotations=annotations)
    previous = root.parent / (root.name + "-previous.json")
    previous.write_bytes((output / "capability_graph.json").read_bytes())
    put(root, "automation_studio/base.py", "VALUE = 99\nclass Owner: pass\n")
    write_capability_map(root, output, annotations=annotations, previous=previous)
    impact = json.loads((output / "impact.json").read_text(encoding="utf-8"))
    assert impact["changed_inputs"] == ["automation_studio/base.py"]
    assert set(impact["affected_features"]) == {"product.base", "product.view"}
    graph = json.loads((output / "capability_graph.json").read_text(encoding="utf-8"))
    assert any(r["via"] == ["product.view", "product.base"] and r["authority"]["id"] == "P0-02a"
               for r in graph["coverage"]["declared_open_dependency_paths"])


def test_annotation_change_and_current_ledger_change_are_not_silent(source_tree):
    root, annotations = source_tree
    _, before = build_capability_map(root, annotations=annotations)
    changed = deepcopy(annotations)
    changed["features"][0]["title"] = "Changed grouping"
    _, after = build_capability_map(root, annotations=changed)
    impact = compare_maps(before, after)
    assert impact["annotation_changed"]
    assert set(impact["affected_features"]) == {"product.base", "product.view"}
    put(root, LEDGER, "| P0-02a | WAITING | Owner | new evidence required |\n")
    _, current = build_capability_map(root, annotations=annotations)
    assert LEDGER in compare_maps(before, current)["changed_inputs"]
    assert current["features"][0]["authority_status"][0]["raw_status"] == "WAITING"
    assert current["features"][1]["evidence"][0]["status"] == "REFERENCE_NOT_FOUND"
    assert any(e["verified_scope"] == "UNPROVEN" for e in current["edges"] if e["kind"] == "recorded_product_runtime_relation")


def test_historical_navigation_does_not_override_current_authority(source_tree):
    root, annotations = source_tree
    put(root, "KOYORI_KEY_SOURCE_READING_INDEX.md", "Historical SEALED: `automation_studio/base.py` and `missing.py`\n")
    _, graph = build_capability_map(root, annotations=annotations)
    rows = graph["historical_source_navigation"]
    assert rows[0]["current_paths"] == ["automation_studio/base.py"]
    assert rows[1]["status"] == "NOT_LOCATED"
    assert graph["features"][0]["authority_status"][0]["raw_status"] == "OPEN / BLOCKING"
    assert graph["static_navigation_associations"]["provider_workers/model.py"] == ["product.base"]


def test_pinned_source_chain_is_not_runtime_or_closure_evidence(source_tree):
    from hashlib import sha256
    root, annotations = source_tree
    raw = (root / "automation_studio/base.py").read_bytes()
    review = {"classification": "SOURCE_CONNECTED", "runner_requirement": "NOT_REQUIRED",
              "steps": [{"path": "automation_studio/base.py", "line": 1, "statement": "VALUE = 1",
                         "source_sha256": sha256(raw).hexdigest(), "kind": "CONTRACT_ANCHOR"}]}
    annotations["features"][0]["chain_review"] = review
    _, graph = build_capability_map(root, annotations=annotations)
    feature = graph["features"][0]
    assert feature["chain_review"]["classification"] == "SOURCE_CONNECTED"
    assert feature["chain_review"]["current_runtime_invoked"] is False
    assert feature["states"]["real_machine"] == "UNKNOWN"
    assert feature["authority_status"][0]["raw_status"] == "OPEN / BLOCKING"
    put(root, "automation_studio/base.py", "VALUE = 2\nclass Owner: pass\n")
    _, changed = build_capability_map(root, annotations=annotations)
    assert changed["features"][0]["chain_review"]["classification"] == "UNKNOWN"
    assert changed["coverage"]["product_chain_review"]["invalidated_source_anchors"]


def test_conditional_dependency_does_not_become_unconditional_block(source_tree):
    root, annotations = source_tree
    annotations["features"][1]["dependency_scopes"] = {"product.base": "OPTIONAL_BRANCH"}
    annotations["features"][1]["p0"] = []
    _, graph = build_capability_map(root, annotations=annotations)
    assert not any(r["via"] == ["product.view", "product.base"]
                   for r in graph["coverage"]["declared_open_dependency_paths"])
    assert any(e.get("dependency_scope") == "OPTIONAL_BRANCH" for e in graph["edges"])


def test_missing_or_duplicate_anchors_stay_unknown(source_tree):
    root, annotations = source_tree
    put(root, "automation_studio/base.py", "if True:\n    class Owner: pass\nelse:\n    class Owner: pass\n")
    _, graph = build_capability_map(root, annotations=annotations)
    assert graph["features"][0]["entries"][0]["status"] == "AMBIGUOUS_SYMBOL"
    assert graph["features"][0]["states"]["implementation"] == "UNKNOWN_OR_INCOMPLETE_ANCHORS"
    assert graph["coverage"]["missing_entry_or_owner_anchors"]
    (root / LEDGER).unlink()
    _, graph = build_capability_map(root, annotations=annotations)
    assert graph["features"][0]["authority_status"][0]["raw_status"] == "UNKNOWN"


def test_parser_handles_encoding_and_does_not_index_local_assignments(tmp_path):
    path = tmp_path / "encoded.py"
    path.write_bytes(b"# coding: latin-1\nTITLE = 'caf\xe9'\nclass Public:\n    field: int = 3\n    def method(self):\n        local = 1\n        return local\n")
    _, tree, failure = read_python_tree(path)
    assert failure is None
    facts = SourceFacts("encoded.py", calls=True)
    facts.visit(tree)
    names = {s["qualified_name"] for s in facts.definitions}
    assert {"TITLE", "Public", "Public.field", "Public.method"} <= names
    assert not any("local" in n for n in names)
    path.write_bytes(b"\xff\xfeBAD")
    _, _, failure = read_python_tree(path)
    assert failure and "source" not in failure and "traceback" not in failure


def test_declarations_are_metadata_only_without_private_values(source_tree):
    root, annotations = source_tree
    put(root, "automation_studio/declarations.py", "SECRET = 'private-contents'\nCAPABILITY_SCHEMA = 'safe.v1'\nspec = NodeSpec(key='tool.press', executor=private())\n")
    put(root, "examples/saved.blueprint_v2.json", json.dumps({"nodes": [], "resources": [], "project_capability_exports": [{"capability_id": "example.safe", "enabled": True}], "private": "sensitive-value"}))
    index, _ = build_capability_map(root, annotations=annotations)
    serialized = json.dumps(index)
    assert "private-contents" not in serialized and "sensitive-value" not in serialized
    assert "safe.v1" in serialized and "tool.press" in serialized and "example.safe" in serialized


def test_map_output_never_overwrites_source_or_unrelated_assets(source_tree):
    root, annotations = source_tree
    with pytest.raises(ValueError, match="UNSAFE"):
        write_capability_map(root, root / "automation_studio/output", annotations=annotations)
    user = root / "my-user-folder"
    put(root, "my-user-folder/keep.txt", "keep bytes")
    with pytest.raises(ValueError, match="REFUSE_OVERWRITE"):
        write_capability_map(root, user, annotations=annotations)
    assert (user / "keep.txt").read_text() == "keep bytes"
    output = root / DEFAULT_OUTPUT
    write_capability_map(root, output, annotations=annotations)
    (output / "not-generated.txt").write_text("preserve")
    with pytest.raises(ValueError, match="UNEXPECTED_FILE"):
        write_capability_map(root, output, annotations=annotations)


def test_html_escapes_untrusted_names_and_remains_offline(source_tree):
    root, annotations = source_tree
    annotations["features"][0]["title"] = "</script><img src=x onerror=alert(1)>"
    index, graph = build_capability_map(root, annotations=annotations)
    html = render_html(index, graph, compare_maps(None, graph), "../../..")
    assert "</script><img" not in html
    assert "\\u003c/script\\u003e" in html
    assert "connect-src 'none'" in html
    assert '<script src="https://' not in html and "fetch(" not in html
    assert "textContent" in html and "innerHTML" not in html


def test_cli_uses_existing_harness_entry_point_without_runtime(source_tree, monkeypatch):
    root, annotations = source_tree
    from dev_harness.cli import app
    import dev_harness.capability_map as module
    original = module.write_capability_map
    monkeypatch.setattr(module, "write_capability_map", lambda root, output, **kw: original(root, output, annotations=annotations, **kw))
    monkeypatch.chdir(root)
    result = CliRunner().invoke(app, ["capability-map"])
    assert result.exit_code == 0, result.output + str(result.exception)
    assert (root / DEFAULT_OUTPUT / "map-manifest.json").exists()


def test_existing_canonical_catalog_is_definition_only(monkeypatch):
    import socket
    import subprocess
    def forbidden(*args, **kwargs):
        raise AssertionError("Runtime activity is forbidden during catalog definition read")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    root = Path(__file__).resolve().parents[1]
    result = _canonical_nodespec_catalog(root)
    assert result["status"] == "CANONICAL_DEFINITION_METADATA_ONLY", result
    assert result["descriptors"] and result["execution_authority"] is False
    assert result["installed_skills_evaluated"] is False


def test_linked_source_is_not_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    put(outside, "private.py", "SECRET = 1")
    root = tmp_path / "repo"
    root.mkdir()
    try:
        (root / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Host does not permit creation of a symlink")
    files, exclusions = discover_audit_sources(root)
    assert not files
    assert any(r["path"] == "linked" and "NOT_FOLLOWED" in r["reason"] for r in exclusions)
