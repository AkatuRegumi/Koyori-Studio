"""Known G0 regressions: durable history cost and repeated navigation catalogs."""
import os

from automation_studio.resident_run_journal import ResidentRunJournalRepository

REGRESSION_META = {"tiers": ("focused",), "area": "b4_g0_journal_and_startup",
                   "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def test_journal_publication_stays_durable_and_snapshots_detached(tmp_path, monkeypatch):
    repository = ResidentRunJournalRepository(tmp_path / "journal.json")
    repository.begin_host_epoch(host_epoch="epoch", host_id="test", process_id=os.getpid(), started_at_ms=1)
    # Explicit I/O load fixture, not a Canonical Run/Receipt or completion proof.
    history = [{"io_load_fixture": [{"payload": [i, str(i), True]} for i in range(3000)]}]
    payload = repository.read()
    payload["history"] = history
    repository._write_locked(payload)
    task_source = {"identity": {"name": "original"}}
    published = repository.mark_run_admitted(host_epoch="epoch", run_id="run", execution_mode="dry_run",
        source_blueprint_path="fixture.blueprint_v2.json", admitted_at_ms=2, may_have_real_input=False,
        task_source=task_source)
    task_source["identity"]["name"] = "changed"
    published["active_run"]["task_source"]["identity"]["name"] = "changed again"
    assert repository.read()["active_run"]["task_source"]["identity"]["name"] == "original"
    for event in ["node_enter", "node_exit"]:
        repository.record_execution_evidence(host_epoch="epoch", evidence={
            "event": event, "run_id": "run", "node_id": "wait", "tick_index": 1, "node_op": "wait"})
        readback = ResidentRunJournalRepository(repository.path).read()
        assert readback["active_run"]["steps"][0]["last_event"] == event
        assert readback["history"] == history
    # SQLite now owns fsync. Fresh connections observe each completed event;
    # transaction/crash tests additionally exercise the before-ACK boundary.
    assert repository.read()["revision"] == published["revision"] + 2
    readback["history"][0]["io_load_fixture"].clear()
    assert repository.read()["history"] == history
    assert repository.read()["active_run"]["steps"][0]["execution_returned"]


def test_module_projection_builds_one_catalog_without_cross_call_cache(monkeypatch):
    from automation_studio.blueprint_v2 import make_minimal_demo_project
    from automation_studio.ui_qt.documents.manager import DocumentManager
    from automation_studio.ui_qt import project_navigation as navigation
    manager = DocumentManager()
    document = manager.add_document(make_minimal_demo_project())
    identity = navigation.project_identity_for_document(document)
    calls = []
    factory = navigation.default_registry
    def catalog():
        calls.append(1)
        return factory()
    monkeypatch.setattr(navigation, "default_registry", catalog)
    first = navigation.build_module_entries(identity, document.project, None)
    assert len(first) > 1 and len(calls) == 1
    second = navigation.build_module_entries(identity, document.project, None)
    assert first == second and len(calls) == 2
