from automation_studio.runtime_plan.detection_bus_preflight import (
    DETECTION_BUS_CLAIM_CONTRACT,
    DETECTION_BUS_CONTRACT,
    DetectionBusPrototype,
    build_detection_bus_preflight,
    check_detection_bus_preflight,
)


def test_detection_bus_preflight_contract_matrix() -> None:
    payload = build_detection_bus_preflight()
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_CONTRACT
    assert payload["claim_ack_contract"] == DETECTION_BUS_CLAIM_CONTRACT
    assert payload["runtime_integration_enabled"] is False
    assert payload["watcher_monitor_migrated"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_preflight(payload) == []


def test_detection_bus_single_claim_and_ack() -> None:
    bus = DetectionBusPrototype(run_id="run_test", default_ttl_ms=500)
    published = bus.publish(
        event_id="evt_test",
        frame_id="frame_test",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        scope="battle",
        state="battle",
        timestamp_monotonic=100.0,
        payload={"matched": True, "point": {"x": 10, "y": 20}},
    )
    assert published["ok"] is True
    claim = bus.claim("evt_test", consumer_id="monitor", run_id="run_test", scope="battle", now_monotonic=100.1)
    assert claim["ok"] is True
    assert bus.claim("evt_test", consumer_id="monitor2", run_id="run_test", scope="battle", now_monotonic=100.2)["reason"] == "event_already_claimed"
    ack = bus.ack(
        "evt_test",
        claim_id=claim["claim_id"],
        consumer_id="monitor",
        run_id="run_test",
        now_monotonic=100.3,
    )
    assert ack["ok"] is True
    assert bus.ack(
        "evt_test",
        claim_id=claim["claim_id"],
        consumer_id="monitor",
        run_id="run_test",
        now_monotonic=100.31,
    )["reason"] == "event_already_acked"


def test_detection_bus_rejects_expired_cross_run_and_scope() -> None:
    bus = DetectionBusPrototype(run_id="run_test", default_ttl_ms=100)
    bus.publish(
        event_id="evt_test",
        frame_id="frame_test",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        scope="battle",
        timestamp_monotonic=50.0,
    )
    expired = bus.query(run_id="run_test", scope="battle", now_monotonic=50.2)
    assert expired["candidate_count"] == 0
    assert "event_expired" in expired["rejections"][0]["reasons"]
    wrong_run = bus.query(run_id="run_other", scope="battle", now_monotonic=50.05)
    assert "run_id_mismatch" in wrong_run["rejections"][0]["reasons"]
    wrong_scope = bus.query(run_id="run_test", scope="menu", now_monotonic=50.05)
    assert "scope_mismatch" in wrong_scope["rejections"][0]["reasons"]
