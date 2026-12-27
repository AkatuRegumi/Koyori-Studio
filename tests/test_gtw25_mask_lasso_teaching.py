"""Compressed coverage and real Qt source-pixel interaction; Windows pending."""
from dataclasses import replace
import base64
import hashlib
import time
import zlib

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog

from automation_studio.gameplay_spatial_mask import SpatialTeachingMask, sample_mask_labels, MAX_MASK_PIXELS, check_mask_payload_budget
from automation_studio.gameplay_mechanic_teaching import (
    MechanicSpatialSample, MechanicRegionObject, MechanicRegionRole, mechanic_geometry, mechanic_records, new_id,
)
from automation_studio.gameplay_teaching_blueprint_candidate import GameplayTeachingBlueprintCandidate
from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError
from automation_studio.ui_qt.gameplay_mask_tools import MaskOverlayCache, labels_from_image, image_from_labels
from automation_studio.ui_qt.replay_review_workbench import AnnotationCanvas, ProjectReplayReviewWidget
from tests.test_gtw25_multiphase_gameplay_teaching import mechanism, save_mechanic, _seek
from tests.test_gtw2_temporal_spatial_teaching import moving_video, _wait
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_gtw2_gameplay_teaching_qt import _begin

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_teaching", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.mark.parametrize("size",[(1600,900),(2560,1440)])
def test_compressed_disconnected_partial_coverage_holes_roundtrip_and_size_budget(size):
    w,h = size; labels = np.zeros((h,w),np.uint8)
    labels[0:200,0:150] = 1  # partly visible region reaches the image edge
    labels[60:130,30:100] = 0  # occluded/unconfirmed hole, not safe
    labels[h-120:h-30,w-200:w-80] = 1  # disconnected second island
    labels[210:260,100:240] = 2  # distinct inference, never observed truth
    mask = SpatialTeachingMask.from_labels(labels)
    reopened = SpatialTeachingMask.from_dict(mask.to_dict())
    assert np.array_equal(reopened.labels(),labels)
    summary = reopened.summary()
    assert summary["marked_pixels"] == np.count_nonzero(labels == 1)
    assert summary["inferred_pixels"] == np.count_nonzero(labels == 2)
    assert summary["unknown_pixels"] == np.count_nonzero(labels == 0)
    assert mask.compressed_bytes < 8192 and mask.compressed_bytes < labels.nbytes/100
    assert mask.to_dict()["unmarked"] == mask.to_dict()["outside"] == "UNKNOWN"
    assert reopened.bounds.x == reopened.bounds.y == 0


@pytest.mark.parametrize("cause",["dimensions","hash","trailing","bomb","outside_safe","overlap","padding","extra"])
def test_malformed_or_unbounded_mask_rejected(cause):
    data = SpatialTeachingMask.from_labels(np.zeros((3,3),np.uint8)).to_dict()
    if cause == "dimensions": data["width"] = MAX_MASK_PIXELS
    elif cause == "hash": data["sha256"] = "sha256:"+"0"*64
    elif cause == "trailing": data["payload"] = base64.b64encode(base64.b64decode(data["payload"])+b"foreign").decode()
    elif cause == "outside_safe": data["outside"] = "SAFE"
    elif cause == "extra": data["runtime_authorized"] = True
    else:
        raw = b"x"*100000 if cause == "bomb" else b"\x80\x00\x80\x00" if cause == "overlap" else b"\x00\x01\x00\x00"
        data["payload"] = base64.b64encode(zlib.compress(raw)).decode()
        data["sha256"] = "sha256:"+hashlib.sha256(raw).hexdigest()
    with pytest.raises(TrainingDatasetProjectError): SpatialTeachingMask.from_dict(data)


def test_unknown_empty_mask_and_old_vectors_preserve_legacy_serialization():
    old = MechanicSpatialSample("frame",None,"ellipse",BoundingBox(3,4,20,14))
    data = old.to_dict(); assert "mask" not in data
    assert MechanicSpatialSample.from_dict(data).to_dict() == data
    labels = sample_mask_labels(old,40,30)
    assert labels[4,3] == 0 and labels[11,13] == 1 and labels[29,39] == 0
    empty = SpatialTeachingMask.from_labels(np.zeros((30,40),np.uint8))
    sample = MechanicSpatialSample("frame",None,"mask",None,mask=empty)
    assert MechanicSpatialSample.from_dict(sample.to_dict()) == sample and empty.summary()["unknown_pixels"] == 1200
    with pytest.raises(TrainingDatasetProjectError): sample_mask_labels(None,8192,8192)
    pending = replace(old,record_id="teaching."+"a"*32,record_revision=1,record_role="danger")
    inferred = sample_mask_labels(pending,40,30)
    assert not np.any(inferred == 1) and np.any(inferred == 2)
    # Compression preflight also bounds documents before any inflation.
    with pytest.raises(TrainingDatasetProjectError,match="TOTAL_PAYLOAD"):
        check_mask_payload_budget([{"samples":[{"mask":{"payload":"x"*1000}}]}],100)


def test_store_masks_preserve_phase_identity_candidates_cas_and_reject_wrong_frame_dimensions(mechanism,tmp_path):
    session,m,records,_ = mechanism
    width,height = session.current_view().frame.width,session.current_view().frame.height
    labels = np.zeros((height,width),np.uint8); labels[10:30,5:45] = 1; labels[35:40,70:100] = 1; labels[12:16,15:25] = 0
    labels[0:4,0:8] = 2
    mask = SpatialTeachingMask.from_labels(labels)
    obj = m.objects[0]; phase = m.phases[0]; old = obj.samples[0]
    sample = MechanicSpatialSample(old.frame_id,old.pts_us,"mask",mask.bounds,review="human_reviewed",mask=mask)
    m = replace(m,objects=(replace(obj,samples=(sample,)+obj.samples[1:]),)+m.objects[1:])
    save_mechanic(session,m)
    loaded = session.store.read_gameplay_mechanics(m.sequence_id,expected_project_id=m.dataset_project_id)[0]
    assert loaded == m and loaded.phases[0].regions[0].object_id == loaded.phases[1].regions[0].object_id
    assert loaded.phases[0].regions[0].role != loaded.phases[1].regions[0].role
    assert np.array_equal(loaded.objects[0].samples[0].mask.labels(),labels)
    # Bounding envelopes and inferred pixels cannot enter the legacy full-shape
    # containment calculation or become a verified safety decision.
    player_id = new_id("zone")
    player = replace(sample,shape="rectangle",region=BoundingBox(15,12,5,3),mask=None)
    p = replace(phase,regions=phase.regions+(MechanicRegionRole(player_id,"player",(old.frame_id,)),))
    mixed = replace(m,objects=(m.objects[0],MechanicRegionObject(player_id,"玩家",(player,))),phases=(p,))
    assert mechanic_geometry(mixed,p,old.frame_id) == ()
    candidate = GameplayTeachingBlueprintCandidate(session.store.root,m.dataset_project_id,m.sequence_id)
    target = tmp_path/"mask_candidate.json"
    assert candidate.build(candidate.bindings,target_path=target) == "BINDINGS_MISSING"
    candidate.save(target); reopened = GameplayTeachingBlueprintCandidate.open(target)
    assert reopened.evidence["mechanics"][0]["mechanic"]["objects"][0]["samples"][0]["mask"] == mask.to_dict()
    assert reopened.state == "BINDINGS_MISSING"
    with pytest.raises(ValueError): reopened.practice_facts()
    before = session.store.path.read_bytes()
    wrong = SpatialTeachingMask.from_labels(np.zeros((height+1,width),np.uint8))
    bad = replace(m,objects=(replace(obj,samples=(replace(sample,mask=wrong,region=None),)),)+m.objects[1:])
    with pytest.raises(TrainingDatasetProjectError,match="FRAME_DIMENSIONS"):
        save_mechanic(session,bad,1)
    assert session.store.path.read_bytes() == before and not session.project.annotations
    prior_project = session.project
    edited = replace(m,objects=(replace(m.objects[0],samples=(replace(sample,review="pending"),)+m.objects[0].samples[1:]),)+m.objects[1:])
    save_mechanic(session,edited,1)
    assert reopened.compile(source_path=target) == "STALE"
    with pytest.raises(TrainingDatasetProjectError,match="REVISION_CONFLICT"):
        session.store.save_gameplay_mechanic(m,expected_revision=prior_project.revision,expected_project_hash=prior_project.project_hash,expected_mechanic_revision=1)


def _drag(canvas,points,qapp):
    positions = [canvas.mapFromScene(x,y) for x,y in points]
    QTest.mousePress(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,positions[0])
    for p in positions[1:]: QTest.mouseMove(canvas.viewport(),p)
    QTest.mouseRelease(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,positions[-1]); qapp.processEvents()


@pytest.mark.parametrize("size",[(1600,900),(2560,1440)])
def test_real_resolution_canvas_tools_clipping_incremental_erase_and_overlay_reuse(qapp,size):
    width,height = size
    canvas = AnnotationCanvas(None); canvas.resize(1000,700); canvas.show()
    image = QImage(width,height,QImage.Format_RGB888); image.fill(Qt.black); canvas.set_pixmap(QPixmap.fromImage(image))
    qapp.processEvents()
    state = {"labels":np.zeros((height,width),np.uint8),"commits":0}
    def begin(): return "scope",state["labels"],"none"
    def commit(token,mask): assert token == "scope"; state.update(labels=mask.labels(),mask=mask,commits=state["commits"]+1)
    errors = []
    helper = canvas.mask_editor
    try:
        helper.configure("free_lasso",30,1,begin,commit,errors.append)
        _drag(canvas,[(100,100),(400,80),(420,270),(250,180),(90,280),(100,100)],qapp)
        assert state["labels"][130,200] == 1 and state["labels"][260,350] == 0  # concave shape, not its envelope
        helper.configure("polygon_lasso",30,1,begin,commit,errors.append)
        for x,y in ((width-150,-80),(width-40,-80),(width-20,220),(width-180,210)):
            QTest.mouseClick(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,canvas.mapFromScene(x,y))
        QTest.keyClick(canvas,Qt.Key_Return); qapp.processEvents()
        assert state["labels"][160,width-30] == 1 and state["labels"][160,width//2] == 0
        helper.configure("brush",50,2,begin,commit,errors.append)
        _drag(canvas,[(600,360),(620,360),(650,365)],qapp)
        assert state["labels"][360,620] == 2
        helper.configure("eraser",20,1,begin,commit,errors.append)
        _drag(canvas,[(620,360),(625,360)],qapp)
        assert state["labels"][360,620] == 0 and np.count_nonzero(state["labels"] == 2) > 0
        assert state["labels"][130,200] == 1 and state["commits"] == 4 and not errors
        assert helper.max_working_bytes == width*height*4 and len(helper.paint_ms) <= 512
        cache = canvas.mask_overlays; cache.for_source("verified source")
        cold = time.perf_counter(); cached = cache.image(state["mask"],"frame/object"); cold = (time.perf_counter()-cold)*1000
        warm = time.perf_counter(); assert cache.image(state["mask"],"frame/object") is cached; warm = (time.perf_counter()-warm)*1000
        assert cache.hits == 1 and cache.decodes == 1 and cache.bytes <= cache.budget_bytes
        print(f"MASK_PERF {width}x{height}: stroke_mean_ms={np.mean(helper.paint_ms):.3f} stroke_p95_ms={np.percentile(helper.paint_ms,95):.3f} overlay_cold_ms={cold:.3f} overlay_warm_ms={warm:.3f} working_bytes={helper.max_working_bytes} cache_bytes={cache.bytes}")
        cache.for_source("another source"); assert cache.bytes == 0
        # Source/frame teardown cancels an unfinished polygon, never commits.
        helper.configure("polygon_lasso",30,1,begin,commit,errors.append)
        QTest.mouseClick(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,canvas.mapFromScene(200,200))
        canvas.hide_frame(); QTest.keyClick(canvas,Qt.Key_Return)
        assert state["commits"] == 4 and helper.image is None
    finally: canvas.close()


def test_image_encoding_and_bounded_overlay_eviction(qapp):
    labels = np.zeros((100,200),np.uint8); labels[10:50,20:70] = 1; labels[60:90,40:160] = 2
    assert np.array_equal(labels_from_image(image_from_labels(labels)),labels)
    cache = MaskOverlayCache(80*1024); cache.for_source("owner")
    mask = SpatialTeachingMask.from_labels(labels)
    for i in range(20): cache.image(mask,"frame."+str(i))
    assert cache.evictions > 0 and cache.bytes <= 80*1024 and cache.peak_bytes <= 80*1024
    cache.clear(); assert cache.bytes == 0


def test_qt_full_frame_partial_brush_eraser_is_unknown_and_polygon_escape(qapp):
    canvas = AnnotationCanvas(None); canvas.resize(640,480); canvas.show()
    frame = QImage(640,480,QImage.Format_RGB888); frame.fill(Qt.black); canvas.set_pixmap(QPixmap.fromImage(frame)); qapp.processEvents()
    state = {"labels":np.zeros((480,640),np.uint8),"commits":0}
    def begin(): return 1,state["labels"],"none"
    def commit(token,mask): state.update(labels=mask.labels(),mask=mask,commits=state["commits"]+1)
    try:
        helper = canvas.mask_editor; helper.configure("brush",30,1,begin,commit)
        _drag(canvas,[(2,3),(2,100)],qapp)
        assert state["labels"][50,0] == 1 and state["labels"][50,30] == 0
        helper.configure("eraser",100,1,begin,commit)
        _drag(canvas,[(2,3),(2,100)],qapp)
        assert state["mask"].bounds is None and state["mask"].summary()["unknown_pixels"] == 640*480
        helper.configure("polygon_lasso",30,1,begin,commit)
        for p in ((100,100),(200,100),(200,200)): QTest.mouseClick(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,canvas.mapFromScene(*p))
        QTest.keyClick(canvas,Qt.Key_Escape); QTest.keyClick(canvas,Qt.Key_Return)
        assert state["commits"] == 2 and helper.image is None
    finally: canvas.close()


def test_qt_stale_gesture_and_over_budget_do_not_modify_draft(mechanism,qapp,monkeypatch):
    session,m,records,_ = mechanism; save_mechanic(session,m)
    panel = ProjectReplayReviewWidget(lambda:None); panel.set_active(True); panel.open_saved_sequence(session.store.root,m.sequence_id)
    try:
        _wait(qapp,lambda: bool(panel._displayed_frame_id)); inspector = _begin(panel,qapp,1)
        editor = inspector.mechanic_editor; editor.mechanic_combo.setCurrentIndex(1); editor.edit_regions.setChecked(True)
        token,labels,_ = editor._begin_mask(); mask = SpatialTeachingMask.from_labels(labels)
        editor.objects.setCurrentIndex(1); before = editor._draft
        editor._commit_mask(token,mask)
        assert editor._draft is before and "已取消" in editor.mask_status.text() and not editor._mask_undo
        token,labels,_ = editor._begin_mask()
        from automation_studio.ui_qt import gameplay_mechanic_teaching as ui
        monkeypatch.setattr(ui,"MAX_MECHANIC_MASK_BYTES",0)
        with pytest.raises(ValueError,match="预算"): editor._commit_mask(token,SpatialTeachingMask.from_labels(labels))
        assert editor._draft is before and not editor._mask_undo
        # Entering pending decode clears both gesture and eligibility.
        panel.timeline_slider.setValue(8); assert not panel._displayed_frame_id and panel.canvas.mask_editor.tool is None
        editor._commit_mask(token,mask); assert editor._draft is before
    finally: panel.close()


@pytest.mark.parametrize("size",[(1600,900),(2560,1440)])
def test_qt_real_resolution_long_stroke_event_latency_and_commit_cost(qapp,size):
    from PySide6.QtCore import QTimer
    width,height = size; canvas = AnnotationCanvas(None); canvas.resize(1000,700); canvas.show()
    frame = QImage(width,height,QImage.Format_RGB888); frame.fill(Qt.black); canvas.set_pixmap(QPixmap.fromImage(frame)); qapp.processEvents()
    labels = np.zeros((height,width),np.uint8); received = []; intervals = []; now = [time.perf_counter()]
    timer = QTimer(); timer.setInterval(5)
    def tick():
        stamp = time.perf_counter(); intervals.append((stamp-now[0])*1000); now[0] = stamp
    timer.timeout.connect(tick); timer.start()
    try:
        canvas.mask_editor.configure("brush",32,1,lambda:("owner",labels,"none"),lambda token,mask:received.append(mask))
        start = canvas.mapFromScene(100,200); QTest.mousePress(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,start,0)
        event_ms = []
        for i in range(120):
            p = canvas.mapFromScene(100+i*5,200+(i%20)*3)
            started = time.perf_counter(); QTest.mouseMove(canvas.viewport(),p,0); qapp.processEvents()
            event_ms.append((time.perf_counter()-started)*1000)
            if i % 20 == 0: QTest.qWait(6)
        started = time.perf_counter(); QTest.mouseRelease(canvas.viewport(),Qt.LeftButton,Qt.NoModifier,p,0); qapp.processEvents()
        commit_ms = (time.perf_counter()-started)*1000
        assert len(received) == 1 and canvas.mask_editor.operations >= 120 and received[0].summary()["marked_pixels"] > 0
        assert intervals and len(canvas.mask_editor.paint_ms) <= 512 and canvas.mask_editor.image is None
        # These are measured offscreen values, not Windows/game acceptance or
        # a timing assertion that becomes flaky under a busy machine.
        print(f"MASK_INTERACTION {width}x{height}: event_mean_ms={np.mean(event_ms):.3f} event_p95_ms={np.percentile(event_ms,95):.3f} timer_max_ms={max(intervals):.3f} commit_ms={commit_ms:.3f}")
    finally: timer.stop(); canvas.close()


def test_product_qt_mask_undo_multiple_objects_review_save_reopen_role_reversal_and_source_fence(mechanism,qapp,monkeypatch):
    session,m,records,_ = mechanism
    panel = ProjectReplayReviewWidget(lambda:None); panel.set_active(True); panel.open_saved_sequence(session.store.root,m.sequence_id)
    monkeypatch.setattr(QInputDialog,"getText",lambda *a,**k:("不规则区域",True))
    try:
        _wait(qapp,lambda: bool(panel._displayed_frame_id)); inspector = _begin(panel,qapp,1)
        editor = inspector.mechanic_editor; editor.new_button.click(); editor.end.setValue(4); editor.new_object()
        oid = editor._object().object_id
        editor.shape.setCurrentIndex(editor.shape.findData("brush")); editor.brush_size.setValue(12)
        _drag(panel.canvas,[(20,20),(30,20)],qapp)
        initial = editor._object().samples[0].mask
        _drag(panel.canvas,[(80,60),(95,60)],qapp)
        second = editor._object().samples[0].mask
        assert second.summary()["marked_pixels"] > initial.summary()["marked_pixels"] and editor._mask_undo_bytes < 32*1024*1024
        editor.mask_undo_button.click(); assert editor._object().samples[0].mask.sha256 == initial.sha256
        editor.mask_layer.setCurrentIndex(1); _drag(panel.canvas,[(60,35),(65,35)],qapp)
        editor.review_sample(); assert editor._object().samples[0].review == "human_reviewed"
        assert editor._object().samples[0].mask.summary()["inferred_pixels"] > 0
        editor.new_object(); oid2 = editor._object().object_id
        editor.mask_layer.setCurrentIndex(0); _drag(panel.canvas,[(40,50),(50,50)],qapp)
        assert oid != oid2 and len(editor._draft.objects) == 2
        # Partial polygon loses scope on a frame change and cannot paint frame 2.
        editor.shape.setCurrentIndex(editor.shape.findData("polygon_lasso"))
        QTest.mouseClick(panel.canvas.viewport(),Qt.LeftButton,Qt.NoModifier,panel.canvas.mapFromScene(10,10))
        before = editor._draft; _seek(panel,qapp,2); QTest.keyClick(panel.canvas,Qt.Key_Return)
        assert editor._draft == before
        editor.add_phase(); editor.end.setValue(5)
        editor.objects.setCurrentIndex(editor.objects.findData(oid)); editor.role.setCurrentIndex(editor.role.findData("safe"))
        editor.shape.setCurrentIndex(editor.shape.findData("free_lasso"))
        _drag(panel.canvas,[(10,10),(50,10),(40,45),(15,40),(10,10)],qapp)
        editor.save_button.click(); assert "机制已保存" in editor.status.text(),editor.status.text()
        saved = mechanic_records(panel.session.project)[0]
        assert saved.phases[0].regions[0].object_id == saved.phases[1].regions[0].object_id == oid
        assert [p.regions[0].role for p in saved.phases] == ["danger","safe"]
        assert not panel.session.project.annotations and not editor._mask_undo
        inspector.candidate_editor.create_from_saved()
        candidate = inspector.candidate_editor.candidate
        assert candidate.evidence["mechanics"][0]["mechanic"] == saved.to_dict()
        def texts(item):
            return [item.text(0),item.text(1)]+[text for i in range(item.childCount()) for text in texts(item.child(i))]
        tree = inspector.candidate_editor.evidence_tree
        assert any("Mask" in t for i in range(tree.topLevelItemCount()) for t in texts(tree.topLevelItem(i)))
        assert not inspector.candidate_editor.verify_button.isEnabled()
    finally: panel.close()
    reopened = ProjectReplayReviewWidget(lambda:None); reopened.set_active(True); reopened.open_saved_sequence(session.store.root,m.sequence_id)
    try:
        _wait(qapp,lambda: bool(reopened._displayed_frame_id)); inspector = _begin(reopened,qapp,1)
        editor = inspector.mechanic_editor; editor.mechanic_combo.setCurrentIndex(1)
        assert editor._draft == saved
        _seek(reopened,qapp,2)
        assert "屏幕外 UNKNOWN" in editor.region_status.text()
        assert reopened.canvas.mask_overlays.bytes > 0
        reopened.teaching_button.click(); assert reopened.canvas.mask_editor.tool is None
        reopened.close(); assert reopened.canvas.mask_overlays.bytes == 0
    finally: reopened.close()
