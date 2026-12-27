"""Real Store transactions over formal saved capture sequences, no live input."""
from dataclasses import replace
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.gameplay_strategy_teaching import (
    GameplayTeachingRecord, TEACHING_KEY, make_teaching_record, sequence_frames,
    teaching_records, validate_teaching_reference,
)
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, BoundingBox, TrainingDatasetProjectError
from tests.test_gtw1_gameplay_replay_timeline import _recorded_project

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_teaching", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _record(session, sequence=0, **fields):
    chosen = session.capture_sequences()[sequence]
    frames = sequence_frames(session.project, chosen.sequence_id)
    values = dict(sequence_id=chosen.sequence_id, start_frame_id=frames[0].frame_id,
        end_frame_id=frames[-1].frame_id, kind="danger_action", description="线索出现后提前离开危险区",
        suggestion="提前跳跃", success_note="落地且未受伤", region=BoundingBox(3, 4, 12, 15),
        region_frame_id=frames[0].frame_id)
    values.update(fields)
    return make_teaching_record(session.project, **values)


def _save(session, record, **kwargs):
    return session.save_gameplay_teaching(record, expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash, **kwargs)


def _training_truth(project):
    return {k: project.to_dict()[k] for k in ("classes", "frames", "annotations", "tracks", "hard_samples", "split")}


@pytest.mark.parametrize("sequence", [0, 1])
def test_teaching_all_tracks_survives_reopen_and_never_changes_yolo_truth(tmp_path, sequence):
    f = _recorded_project(tmp_path)
    session = ReplayReviewSession(f["store"].root)
    truth = _training_truth(session.project)
    pixels = {p: p.read_bytes() for p in f["store"].frame_root.iterdir()}
    f["store"].export_yolo_detect(tmp_path / "before_export")
    created = []
    for kind in ("observation", "danger_action", "result_verification"):
        record = _record(session, sequence, kind=kind, review_status="human_reviewed")
        _save(session, record)
        created.append(record)
    reopened = ReplayReviewSession(session.store.root)
    assert teaching_records(reopened.project) == tuple(created)
    assert _training_truth(reopened.project) == truth
    assert all(p.read_bytes() == content for p, content in pixels.items())
    seq = session.capture_sequences()[sequence]
    assert reopened.store.read_gameplay_teaching(seq.sequence_id, expected_project_id=session.project.project_id) == tuple(created)
    assert validate_teaching_reference(reopened.project, created[0]) == (0, seq.frame_count - 1)
    f["store"].export_yolo_detect(tmp_path / "after_export")
    def labels(folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*.txt")}
    assert labels(tmp_path / "before_export") == labels(tmp_path / "after_export")
    assert set(reopened.project.to_dict()[TEACHING_KEY]) == {"schema", "records"}
    assert all(r.source == "human_annotation" for r in created)
    assert not {"verified", "actual_input", "run_id", "execution_authority"}.intersection(created[0].to_dict())


def test_update_repeat_save_delete_are_exact_record_cas(tmp_path):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    record = _record(session)
    _save(session, record)
    before = session.store.path.read_bytes()
    _save(session, record, expected_record_revision=1)
    assert session.store.path.read_bytes() == before
    edited = replace(record, description="看到线索后等待下一阶段", region=None, region_frame_id="")
    _save(session, edited, expected_record_revision=1)
    current = teaching_records(session.project)[0]
    assert current.revision == 2 and current.description == edited.description
    assert current.record_id == record.record_id and current.region is None
    with pytest.raises(TrainingDatasetProjectError, match="GAMEPLAY_TEACHING_RECORD_CONFLICT"):
        _save(session, edited, expected_record_revision=1)
    session.delete_gameplay_teaching(current.record_id, expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash, expected_record_revision=2)
    assert teaching_records(session.project) == () and session.frame_count == 8


def test_concurrent_cursor_does_not_rebase_or_overwrite_teaching(tmp_path):
    root = _recorded_project(tmp_path)["store"].root
    first, second = ReplayReviewSession(root), ReplayReviewSession(root)
    a, b = _record(first), _record(second, sequence=1)
    _save(first, a)
    before = first.store.path.read_bytes()
    with pytest.raises(TrainingDatasetProjectError, match="REVISION_CONFLICT"):
        _save(second, b)
    assert first.store.path.read_bytes() == before and teaching_records(first.project) == (a,)
    second.reload(); _save(second, b)
    assert teaching_records(second.project) == (a, b)


def test_same_revision_manifest_change_is_rejected_by_hash(tmp_path):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    record = _record(session)
    changed = replace(session.project, display_name="Independently edited").with_commit_hash()
    session.store._atomic_write_unlocked(changed)
    before = session.store.path.read_bytes()
    with pytest.raises(TrainingDatasetProjectError, match="GAMEPLAY_TEACHING_PROJECT_CHANGED"):
        _save(session, record)
    assert session.store.path.read_bytes() == before


@pytest.mark.parametrize("fault", ["cross_sequence", "reversed", "foreign_dataset", "outside_region", "foreign_region"])
def test_invalid_range_or_region_is_rejected_without_commit(tmp_path, fault):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    record = _record(session)
    if fault == "cross_sequence": record = replace(record, end_frame_id=session.project.frames[-1].frame_id)
    elif fault == "reversed": record = replace(record, start_frame_id=record.end_frame_id, end_frame_id=record.start_frame_id)
    elif fault == "foreign_dataset": record = replace(record, dataset_project_id="another.dataset")
    elif fault == "outside_region": record = replace(record, region=BoundingBox(2, 3, 1000, 1000))
    else: record = replace(record, region_frame_id=session.project.frames[-1].frame_id)
    before = session.store.path.read_bytes()
    with pytest.raises(TrainingDatasetProjectError): _save(session, record)
    assert session.store.path.read_bytes() == before


@pytest.mark.parametrize("fault", ["missing", "corrupt", "order", "provenance", "foreign_manifest"])
def test_consumer_revalidates_formal_source_and_never_reinterprets_old_records(tmp_path, fault):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    record = _record(session)
    _save(session, record)
    current = session.project
    path = session.store.root / current.frames[0].relative_path
    if fault == "missing": path.unlink()
    elif fault == "corrupt": path.write_bytes(b"corrupt saved image")
    elif fault == "foreign_manifest":
        foreign = AnnotationProjectStore(tmp_path / "foreign")
        foreign.create(project_id="foreign.dataset", display_name="Foreign", classes=[])
        session.store.path.write_bytes(foreign.path.read_bytes())
    else:
        frames = list(current.frames)
        if fault == "order": frames[0], frames[1] = frames[1], frames[0]
        else:
            extras = dict(frames[0].extras)
            extras["capture_sequence"] = {**extras["capture_sequence"], "timestamp": "foreign acquisition time"}
            frames[0] = replace(frames[0], extras=extras)
        session.store._atomic_write_unlocked(replace(current, frames=tuple(frames)).with_commit_hash())
    before = session.store.path.read_bytes()
    with pytest.raises(TrainingDatasetProjectError):
        session.store.read_gameplay_teaching(record.sequence_id, expected_project_id=current.project_id)
    assert session.store.path.read_bytes() == before


def test_dataset_relocation_and_other_recording_append_preserve_existing_evidence(tmp_path):
    f = _recorded_project(tmp_path / "original")
    session = ReplayReviewSession(f["store"].root)
    first, second = _record(session), _record(session, sequence=1)
    _save(session, first); _save(session, second)
    new_root = tmp_path / "relocated"
    assert f["store"].root.is_relative_to(tmp_path) and new_root.is_relative_to(tmp_path)
    shutil.move(str(f["store"].root), str(new_root))
    relocated = AnnotationProjectStore(new_root)
    assert relocated.read_gameplay_teaching(first.sequence_id, expected_project_id=session.project.project_id) == (first,)
    assert relocated.read_gameplay_teaching(second.sequence_id, expected_project_id=session.project.project_id) == (second,)
    assert not f["store"].root.exists()
    assert str(tmp_path) not in json.dumps(teaching_records(relocated.load())[0].to_dict())


def test_failed_durable_write_never_reports_or_persists_a_teaching_record(tmp_path, monkeypatch):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    before = session.store.path.read_bytes()
    def fail(_project): raise OSError("disk full during teaching commit")
    monkeypatch.setattr(session.store, "_atomic_write_unlocked", fail)
    with pytest.raises(OSError, match="disk full"): _save(session, _record(session))
    assert session.store.path.read_bytes() == before and teaching_records(session.store.load()) == ()


@pytest.mark.parametrize("field,value", [("source", "provider_success"), ("review_status", "VERIFIED"),
    ("review_status", "EXECUTED_CLEAN"), ("revision", True), ("description", "   "),
    ("actual_key", "Space"), ("region", {"x": float("nan"), "y": 0, "width": 3, "height": 4})])
def test_contract_rejects_fake_authority_and_invalid_fields(tmp_path, field, value):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    data = _record(session).to_dict(); data[field] = value
    with pytest.raises(TrainingDatasetProjectError): GameplayTeachingRecord.from_dict(data)


def test_snapshot_is_required_and_recording_cannot_be_silently_retargeted(tmp_path):
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    record = _record(session)
    with pytest.raises(TrainingDatasetProjectError, match="SNAPSHOT_REQUIRED"):
        session.store.save_gameplay_teaching(record, expected_revision=None, expected_project_hash="")
    _save(session, record)
    other = _record(session, sequence=1)
    with pytest.raises(TrainingDatasetProjectError, match="REFERENCE_CHANGED"):
        _save(session, replace(other, record_id=record.record_id), expected_record_revision=1)


def test_explicit_invalid_teaching_document_is_not_treated_as_absent(tmp_path):
    from automation_studio.training_dataset_project import _project_hash
    session = ReplayReviewSession(_recorded_project(tmp_path)["store"].root)
    assert teaching_records(session.project) == ()
    broken = session.project.to_dict()
    broken[TEACHING_KEY] = None
    broken["project_hash"] = _project_hash(broken)  # malformed document with internally consistent hash
    session.store.path.write_text(json.dumps(broken), encoding="utf-8")
    with pytest.raises(TrainingDatasetProjectError, match="GAMEPLAY_TEACHING_DOCUMENT_INVALID"):
        session.store.load()


def test_teaching_presentation_has_no_persistence_capture_or_execution_ports():
    import ast
    import automation_studio.gameplay_strategy_teaching as contract
    import automation_studio.ui_qt.gameplay_teaching_timeline as ui
    forbidden = {"Runner", "run_canonical_product", "capture_once", "capture_frame", "configure_observation",
        "send_input", "dispatch_input", "write_text", "write_bytes", "AnnotationProjectStore",
        "LearnedCapabilityRegistry", "LiveCaptureLabelSession", "AuthoritativeVisualRecording"}
    for module in (contract, ui):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        names.update(node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute))
        assert not names.intersection(forbidden)
