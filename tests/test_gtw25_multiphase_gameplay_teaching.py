"""Real H.264/Store/Replay/Blueprint and Qt contracts; no live game claim."""
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog, QMessageBox

from automation_studio.gameplay_mechanic_teaching import (
    GameplayMechanicTeaching, MechanicPhase, MechanicFrameReference, MechanicRecordReference,
    MechanicRegionObject, MechanicRegionRole, MechanicSpatialSample, new_id, mechanic_records,
    validate_mechanic_reference, role_samples, phase_transition_truth, mechanic_geometry,
)
from automation_studio.gameplay_strategy_teaching import make_teaching_record, sequence_frames, teaching_records
from automation_studio.gameplay_spatial_teaching import propose_spatial_keyframes
from automation_studio.gameplay_teaching_blueprint_candidate import GameplayTeachingBlueprintCandidate, TeachingCandidateBindings, KEY
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw2_temporal_spatial_teaching import moving_video, _wait
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_gtw2_gameplay_teaching_qt import _begin
from tests.test_gtw3_gameplay_teaching_blueprint_candidate import resource_seed
from tests.test_gtw3_gameplay_teaching_blueprint_candidate import scenario

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_teaching", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def save_mechanic(session, m, prior=None):
    result = session.store.save_gameplay_mechanic(m, expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash, expected_mechanic_revision=prior)
    session.reload()
    return next(x for x in mechanic_records(result) if x.mechanic_id == m.mechanic_id)


@pytest.fixture
def mechanism(moving_video):
    session, record, seed, boxes = moving_video
    frames = sequence_frames(session.project, record.sequence_id)
    records = []
    for kind in ("observation", "danger_action", "result_verification"):
        r = make_teaching_record(session.project, sequence_id=record.sequence_id,
            start_frame_id=frames[0].frame_id, end_frame_id=frames[-1].frame_id, kind=kind,
            description="人工阶段解释 · " + kind, review_status="human_reviewed")
        session.save_gameplay_teaching(r, expected_revision=session.project.revision, expected_project_hash=session.project.project_hash)
        records.append(r)
    def ref(i): return MechanicFrameReference(frames[i].frame_id, session.video_pts_for_frame(frames[i].frame_id))
    family = 0 if frames[0].width == 160 else 1
    intervals = ((0,1),(2,3),(4,4),(6,6),(7,8)) if family == 0 else ((0,2),(3,4),(6,8))
    roles = ("danger","safe","safe","danger","safe") if family == 0 else ("safe","danger","safe")
    zone, timer, second = new_id("zone"), new_id("zone"), new_id("zone")
    keys = tuple(MechanicSpatialSample(ref(i).frame_id,ref(i).pts_us,"ellipse" if family == 0 else "rectangle",
        boxes[i],review="human_reviewed") for i in sorted({i for lo,hi in intervals for i in (lo,hi)}))
    timing = tuple(replace(s,region=BoundingBox(s.region.x+4,s.region.y+4,8+i*2,6+i*2)) for i,s in enumerate(keys))
    objects = (MechanicRegionObject(zone,"同一空间对象",keys),MechanicRegionObject(timer,"时机提示",timing),
        MechanicRegionObject(second,"独立对象（可同角色同帧）",keys))
    phases = tuple(MechanicPhase(new_id("phase"),f"独立阶段 {j+1}",ref(lo),ref(hi),
        records=tuple(MechanicRecordReference(r.kind,r.record_id,r.revision) for r in records),
        regions=(MechanicRegionRole(zone,role,tuple(dict.fromkeys((ref(lo).frame_id,ref(hi).frame_id)))),
            MechanicRegionRole(timer,"timing_indicator",(ref(lo).frame_id,)),
            MechanicRegionRole(second,role,(ref(lo).frame_id,))),
        transition_frames=(ref(lo),) if j != 2 else (),
        entry_note="承接上一阶段；需要观察，不凭时间进入",action_note="选择正式动作；文字不是键盘事实",
        transition_note="在证据帧人工观察到阶段变化" if j != 2 else "未看到新预警",
        success_note="仍需正式后验",uncertainty_note="没有机器确认伤害边界",
        warning_status="no_new_warning" if j == 2 else "observed",
        evidence_state="UNKNOWN" if j == 2 else "HUMAN_OBSERVED",review_status="human_reviewed")
        for j,((lo,hi),role) in enumerate(zip(intervals,roles)))
    mechanic = GameplayMechanicTeaching(new_id("mechanic"),session.project.project_id,record.sequence_id,
        record.sequence_fingerprint,"区域反转" if family == 0 else "进度与安全平台",phases,objects)
    return session,mechanic,records,family


def test_order_roles_timing_provenance_transaction_and_reopen(mechanism):
    session,m,records,family = mechanism
    old_records = [r.to_dict() for r in teaching_records(session.project)]
    saved = save_mechanic(session,m)
    assert saved == m
    assert session.store.read_gameplay_mechanics(m.sequence_id,expected_project_id=m.dataset_project_id) == (m,)
    assert [r.to_dict() for r in teaching_records(session.project)] == old_records
    assert not session.project.annotations and not session.project.tracks
    assert m.phases[0].regions[0].object_id == m.phases[1].regions[0].object_id
    assert m.phases[0].regions[0].role != m.phases[1].regions[0].role
    assert len(role_samples(m,m.phases[0],m.phases[0].start.frame_id)) == 3
    # No old geometry/role carried to a new frame or later phase.
    assert role_samples(m,m.phases[0],m.phases[-1].end.frame_id) == ()
    assert phase_transition_truth(m.phases[2]) == "UNKNOWN"
    assert m.phases[2].warning_status == "no_new_warning"
    assert m.objects[1].samples[0].region != m.objects[0].samples[0].region
    revision = session.project.revision
    assert save_mechanic(session,m,1) == m and session.project.revision == revision
    changed = save_mechanic(session,replace(m,name="重新解释",phases=m.phases[:-1]),1)
    assert changed.revision == 2 and len(changed.phases) == len(m.phases)-1
    changed = save_mechanic(session,replace(changed,phases=changed.phases+(m.phases[-1],)),2)
    assert changed.revision == 3
    with pytest.raises(TrainingDatasetProjectError,match="PHASE_ORDER"):
        save_mechanic(session,replace(changed,phases=tuple(reversed(changed.phases))),3)
    session.store.delete_gameplay_mechanic(changed.mechanic_id,expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash,expected_mechanic_revision=3)
    session.reload(); assert mechanic_records(session.project) == () and teaching_records(session.project)


@pytest.mark.parametrize("cause",["pts","foreign_frame","foreign_object","record_revision","geometry","unknown_transition"])
def test_exact_evidence_rejections_leave_manifest_unchanged(mechanism,cause):
    session,m,records,_ = mechanism
    before = session.store.path.read_bytes(); p = m.phases[0]
    if cause == "pts": p = replace(p,start=replace(p.start,pts_us=p.start.pts_us+1))
    elif cause == "foreign_frame": p = replace(p,end=replace(p.end,frame_id="foreign.frame"))
    elif cause == "foreign_object": p = replace(p,regions=(replace(p.regions[0],object_id=new_id("zone")),))
    elif cause == "record_revision": p = replace(p,records=(replace(p.records[0],revision=9),))
    elif cause == "geometry":
        obj = m.objects[0]; m = replace(m,objects=(replace(obj,samples=(replace(obj.samples[0],region=BoundingBox(0,0,99999,5)),)),)+m.objects[1:])
    else: p = replace(p,transition_frames=())
    m = replace(m,phases=(p,)+m.phases[1:])
    with pytest.raises(TrainingDatasetProjectError): save_mechanic(session,m)
    assert session.store.path.read_bytes() == before


def test_cas_and_source_record_drift_revoke_full_candidate(mechanism,tmp_path):
    session,m,records,_ = mechanism
    save_mechanic(session,m)
    candidate = GameplayTeachingBlueprintCandidate(session.store.root,m.dataset_project_id,m.sequence_id)
    snapshot = session.project
    save_mechanic(session,replace(m,name="其他编辑器"),1)
    with pytest.raises(TrainingDatasetProjectError,match="REVISION_CONFLICT"):
        session.store.save_gameplay_mechanic(m,expected_revision=snapshot.revision,expected_project_hash=snapshot.project_hash,expected_mechanic_revision=1)
    with pytest.raises(ValueError,match="变化"): candidate.revalidate()
    session.save_gameplay_teaching(replace(records[0],description="已修改观察解释"),expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash,expected_record_revision=1)
    with pytest.raises(TrainingDatasetProjectError,match="TEACHING_SOURCE_CHANGED"):
        session.store.read_gameplay_mechanics(m.sequence_id,expected_project_id=m.dataset_project_id)


def test_complete_mechanism_in_normal_candidate_fail_closed_save_reopen_and_single_skill_compatibility(mechanism,tmp_path):
    session,m,records,family = mechanism
    save_mechanic(session,m)
    candidate = GameplayTeachingBlueprintCandidate(session.store.root,m.dataset_project_id,m.sequence_id)
    seed = tmp_path/"resources.json"; trigger,result,action,key = resource_seed(seed,family)
    candidate.select_resources(seed)
    b = TeachingCandidateBindings(*(r.record_id for r in records),trigger_path=trigger,verification_path=result,
        semantic_action=action,timing="immediate",targetless_confirmed=True,human_confirmed=True,mechanic_id=m.mechanic_id)
    path = tmp_path/"mechanism.blueprint_v2.json"
    assert candidate.build(b,target_path=path) == "BINDINGS_MISSING"
    assert all(any(f"阶段 {i+1}" in g for g in candidate.gaps) for i in range(len(m.phases)))
    candidate.save(path)
    reopened = GameplayTeachingBlueprintCandidate.open(path)
    assert reopened.state == "BINDINGS_MISSING" and reopened.compile_result is None
    assert load_blueprint_v2(path).meta[KEY]["evidence"]["mechanics"][0]["mechanic"] == m.to_dict()
    captures = reopened.evidence["mechanics"][0]["source_frames"]
    assert any(c["video_capture"][2].startswith("source.") for c in captures)
    with pytest.raises(ValueError): reopened.practice_facts()
    assert not any(n.spec.startswith("controller.") for n in reopened.project.nodes)
    # Explicit independent three-track authoring still uses the standard compiler.
    assert candidate.build(replace(b,mechanic_id=""),target_path=tmp_path/"single.json") == "COMPILE_OK"
    assert candidate.compile_result is not None
    edited = replace(m,objects=(replace(m.objects[0],name="区域身份说明已修改"),)+m.objects[1:])
    save_mechanic(session,edited,1)
    assert reopened.compile(source_path=path) == "STALE"


def test_pending_tracker_reference_cannot_be_promoted_inside_mechanic(moving_video,monkeypatch):
    session,record,seed,_ = moving_video
    proposals,_,_ = propose_spatial_keyframes(session.store.root,record,seed,max_frames=3,reader=session)
    record = replace(record,spatial_keyframes=(seed,)+proposals)
    session.save_gameplay_teaching(record,expected_revision=session.project.revision,expected_project_hash=session.project.project_hash)
    key = proposals[0]; oid = new_id("zone")
    sample = MechanicSpatialSample(key.frame_id,key.pts_us,key.shape,key.region,key.review,record.record_id,1,key.role)
    samples = tuple(MechanicSpatialSample(k.frame_id,k.pts_us,k.shape,k.region,k.review,record.record_id,1,k.role) for k in proposals)
    p = MechanicPhase(new_id("phase"),"缺少转场证据",MechanicFrameReference(seed.frame_id,0),
        MechanicFrameReference(proposals[-1].frame_id,proposals[-1].pts_us),regions=(MechanicRegionRole(oid,"safe",tuple(k.frame_id for k in proposals)),),
        records=(MechanicRecordReference(record.kind,record.record_id,1),))
    m = GameplayMechanicTeaching(new_id("mechanic"),record.dataset_project_id,record.sequence_id,record.sequence_fingerprint,
        "待复核建议",(p,),(MechanicRegionObject(oid,"区域",samples),))
    from automation_studio import gameplay_mechanic_teaching as contract
    validate = contract.validate_teaching_reference; calls = []
    def counted(*args,**kwargs):
        calls.append(args[1].record_id); return validate(*args,**kwargs)
    monkeypatch.setattr(contract,"validate_teaching_reference",counted)
    validate_mechanic_reference(session.project,m,root=session.store.root)
    assert calls == [record.record_id]  # one full index check despite multiple real samples + phase ref
    save_mechanic(session,m)
    forged = replace(m,objects=(replace(m.objects[0],samples=(replace(sample,review="human_reviewed"),)+samples[1:]),))
    with pytest.raises(TrainingDatasetProjectError,match="SPATIAL_SOURCE_CHANGED"): save_mechanic(session,forged,1)
    assert phase_transition_truth(p) == "UNKNOWN"


def test_geometry_requires_same_frame_review_and_keeps_human_roles_separate(mechanism):
    session,m,records,_ = mechanism
    player_id = new_id("zone")
    phase = m.phases[1]; sample = next(s for s in m.objects[0].samples if s.frame_id == phase.start.frame_id)
    player = MechanicRegionObject(player_id,"玩家",(replace(sample,region=BoundingBox(sample.region.x+3,sample.region.y+3,5,5)),))
    phase = replace(phase,regions=phase.regions+(MechanicRegionRole(player_id,"player",(sample.frame_id,)),),
        action_target_object_id=m.objects[0].object_id)
    m = replace(m,objects=m.objects+(player,),phases=(m.phases[0],phase)+m.phases[2:])
    save_mechanic(session,m)
    facts = mechanic_geometry(m,phase,sample.frame_id)
    assert facts and all(f["human_region_role"] == phase.regions[0].role for f in facts)
    assert all(f["coordinate_space"] == "screen_pixels" and f["overlap"] == "YES" for f in facts)
    assert all("damage" not in f and "success" not in f for f in facts)
    pending = replace(m,objects=m.objects[:-1]+(replace(player,samples=(replace(player.samples[0],review="pending"),)),))
    assert mechanic_geometry(pending,phase,sample.frame_id) == ()
    assert mechanic_geometry(m,phase,m.phases[0].start.frame_id) == ()


def test_modified_video_rejected_before_mechanic_or_candidate_use(mechanism):
    session,m,records,_ = mechanism
    save_mechanic(session,m)
    from automation_studio.gameplay_video import video_assets,media_path
    asset = video_assets(session.project)[0]
    path = media_path(session.store.root,asset["media_path"])
    path.write_bytes(path.read_bytes()+b"replacement")
    with pytest.raises(TrainingDatasetProjectError):
        session.store.read_gameplay_mechanics(m.sequence_id,expected_project_id=m.dataset_project_id)


def test_pre_extension_saved_blueprint_bindings_reopen_without_rewriting_history(scenario):
    from automation_studio.blueprint_v2 import save_blueprint_v2
    candidate,bindings,replay,records,path,_ = scenario
    try:
        assert candidate.build(bindings,target_path=path) == "COMPILE_OK"
        candidate.save(path)
        project = load_blueprint_v2(path)
        del project.meta[KEY]["bindings"]["mechanic_id"]
        save_blueprint_v2(project,path)
        original = path.read_bytes()
        assert GameplayTeachingBlueprintCandidate.open(path).state == "COMPILE_OK"
        assert path.read_bytes() == original and "mechanics" not in project.meta[KEY]["evidence"]
    finally: replay.close()


def _seek(panel,qapp,index):
    panel.timeline_slider.setValue(index)
    _wait(qapp,lambda: panel._displayed_frame_id == panel.session.current_frame_id)


def test_qt_create_two_phases_role_reversal_draw_review_save_reopen_candidate(mechanism,qapp,monkeypatch):
    session,m,records,_ = mechanism
    panel = ProjectReplayReviewWidget(lambda:None); panel.set_active(True); panel.open_saved_sequence(session.store.root,m.sequence_id)
    errors = []
    import sys
    monkeypatch.setattr(sys,"excepthook",lambda kind,value,trace: errors.append(value))
    try:
        _wait(qapp,lambda: bool(panel._displayed_frame_id)); inspector = _begin(panel,qapp,1)
        editor = inspector.mechanic_editor; editor.new_button.click(); editor.name.setText("两阶段机制")
        editor.phase_name.setText("危险阶段"); editor.end.setValue(2)
        for combo,record in zip(editor.record_boxes,records): combo.setCurrentIndex(combo.findData(record.record_id))
        editor.notes["transition_note"].setText("人工观察变化")
        editor.add_transition()
        monkeypatch.setattr(QInputDialog,"getText",lambda *a,**k:("同一区域",True))
        editor.new_object(); oid = editor._object().object_id
        editor.shape.setCurrentIndex(editor.shape.findData("ellipse"))
        # Actual Qt pointer -> source-coordinate draw -> exact mechanic sample.
        first,last = panel.canvas.mapFromScene(20,20),panel.canvas.mapFromScene(50,50)
        QTest.mousePress(panel.canvas.viewport(),Qt.LeftButton,Qt.NoModifier,first)
        QTest.mouseMove(panel.canvas.viewport(),last)
        QTest.mouseRelease(panel.canvas.viewport(),Qt.LeftButton,Qt.NoModifier,last)
        assert editor._object().samples and inspector._spatial == ()
        editor.review_sample(); assert editor._object().samples[0].review == "human_reviewed"
        editor.review.setCurrentIndex(editor.review.findData("human_reviewed"))
        editor.evidence.setCurrentIndex(editor.evidence.findData("HUMAN_OBSERVED"))
        _seek(panel,qapp,2); editor.add_phase(); editor.phase_name.setText("安全阶段"); editor.end.setValue(4)
        for combo,record in zip(editor.record_boxes,records): combo.setCurrentIndex(combo.findData(record.record_id))
        editor.role.setCurrentIndex(editor.role.findData("safe"))
        editor.box_drawn(BoundingBox(28,24,30,30)); editor.review_sample()
        editor.warning.setCurrentIndex(editor.warning.findData("no_new_warning"))
        editor.notes["uncertainty_note"].setText("没有新预警；转场未知")
        editor.save_button.click()
        assert "机制已保存" in editor.status.text(),editor.status.text()
        saved = mechanic_records(panel.session.project)[0]
        assert len(saved.phases) == 2 and saved.phases[0].regions[0].object_id == saved.phases[1].regions[0].object_id == oid
        assert [p.regions[0].role for p in saved.phases] == ["danger","safe"]
        assert saved.phases[1].evidence_state == "UNKNOWN"
        assert len(editor.timeline_mechanics()) == 1
        assert any(str(item.data(0)).startswith("phase:") for item in inspector.timeline.scene().items())
        snapshot = editor._snapshot; items = tuple(editor.phases.item(i) for i in range(editor.phases.count()))
        _seek(panel,qapp,3); _seek(panel,qapp,2)
        assert editor._snapshot == snapshot and tuple(editor.phases.item(i) for i in range(editor.phases.count())) == items
        assert any(str(i.data(0)).startswith("teaching:mechanic:") for i in panel.canvas.scene().items())
        # Dragging displays the recorded phase for that frame; it does not
        # silently move/approve the phase editor or carry the safe role back.
        _seek(panel,qapp,0)
        assert editor._phase_index == 1 and editor._draft.phases[1].evidence_state == "UNKNOWN"
        labels = [i.text() for i in panel.canvas.scene().items() if str(i.data(0)) == "teaching:mechanic-label"]
        assert labels and any("危险区域" in label for label in labels) and not any("安全区域" in label for label in labels)
        _seek(panel,qapp,2)
        inspector.candidate_editor.create_from_saved()
        assert inspector.candidate_editor.candidate.evidence["mechanics"][0]["mechanic"] == saved.to_dict()
        assert "完整 2 阶段" in inspector.candidate_editor.mechanic.currentText()
        assert not errors
    finally: panel.close()

    reopened = ProjectReplayReviewWidget(lambda:None); reopened.set_active(True); reopened.open_saved_sequence(session.store.root,m.sequence_id)
    try:
        _wait(qapp,lambda: bool(reopened._displayed_frame_id)); inspector = _begin(reopened,qapp,1)
        editor = inspector.mechanic_editor; editor.mechanic_combo.setCurrentIndex(1)
        assert editor._draft == saved and editor.phases.count() == 2
        editor.phases.setCurrentRow(1); editor.move_phase(-1)
        editor.save_button.click(); assert "PHASE_ORDER" in editor.status.text()
        editor.move_phase(1); editor.remove_phase(); editor.save_button.click()
        assert len(mechanic_records(reopened.session.project)[0].phases) == 1
        assert not errors
    finally: reopened.close()


def test_qt_external_reference_change_retires_overlay_and_draft_cannot_overwrite(mechanism,qapp,monkeypatch):
    session,m,records,_ = mechanism
    save_mechanic(session,m)
    panel = ProjectReplayReviewWidget(lambda:None); panel.set_active(True); panel.open_saved_sequence(session.store.root,m.sequence_id)
    try:
        _wait(qapp,lambda: bool(panel._displayed_frame_id)); inspector = _begin(panel,qapp,1)
        editor = inspector.mechanic_editor; editor.mechanic_combo.setCurrentIndex(1)
        assert not editor._invalid and any(str(i.data(0)).startswith("teaching:mechanic:") for i in panel.canvas.scene().items())
        # Pending decode cannot supply a region or a human review fact.
        panel.timeline_slider.setValue(8)
        assert not panel._displayed_frame_id
        draft = editor._draft
        editor.box_drawn(BoundingBox(2,2,10,10)); editor.add_transition(); editor.review_sample()
        assert editor._draft == draft
        _wait(qapp,lambda: bool(panel._displayed_frame_id))
        session.save_gameplay_teaching(replace(records[0],description="来自另一个编辑器的改变"),
            expected_revision=session.project.revision,expected_project_hash=session.project.project_hash,expected_record_revision=1)
        panel.refresh_source(force=True); panel._render_current()
        _wait(qapp,lambda: bool(panel._displayed_frame_id))
        assert editor._invalid and not editor.save_button.isEnabled()
        assert editor.timeline_mechanics() == ()
        assert not any(str(i.data(0)).startswith("teaching:mechanic:") for i in panel.canvas.scene().items())
        before = session.store.path.read_bytes(); editor.save_button.click()
        assert session.store.path.read_bytes() == before
    finally: panel.close()

def test_qt_cancel_mechanic_switch_preserves_visible_identity_and_no_double_confirmation(mechanism,qapp,monkeypatch):
    session,m,records,_ = mechanism
    save_mechanic(session,m)
    second = replace(m,mechanic_id=new_id("mechanic"),name="第二机制")
    save_mechanic(session,second)
    panel = ProjectReplayReviewWidget(lambda:None); panel.set_active(True); panel.open_saved_sequence(session.store.root,m.sequence_id)
    try:
        _wait(qapp,lambda: bool(panel._displayed_frame_id)); inspector = _begin(panel,qapp,1)
        editor = inspector.mechanic_editor; editor.mechanic_combo.setCurrentIndex(1)
        editor.notes["action_note"].setText("未保存的人工解释")
        snapshot = editor._draft; before = session.store.path.read_bytes()
        monkeypatch.setattr(QMessageBox,"question",lambda *a,**k: QMessageBox.No)
        editor.mechanic_combo.setCurrentIndex(2)
        assert editor.mechanic_combo.currentData() == m.mechanic_id and editor._draft == snapshot and editor._dirty
        assert not editor.select_timeline_phase(second.mechanic_id,second.phases[0].phase_id,second.phases[0].start.frame_id)
        calls = []
        def yes(*a,**k): calls.append(1); return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox,"question",yes)
        assert editor.select_timeline_phase(second.mechanic_id,second.phases[0].phase_id,second.phases[0].start.frame_id)
        assert calls == [1] and editor._draft == second and not editor._dirty
        assert session.store.path.read_bytes() == before
    finally: panel.close()
