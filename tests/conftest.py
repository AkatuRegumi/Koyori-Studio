from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def healthy_device_admission(monkeypatch):
    """Isolate only default Resident Health IPC; keep real admission rules.

    Worker/regression tests must not depend on the user's running Resident.
    Explicit temporary control servers and injected health owners remain real.
    Negative health tests override this IPC port with their own telemetry/errors.
    """
    import time
    from dataclasses import replace

    from automation_studio.device_health_body import DeviceHealthBodyService, DeviceHealthPolicy
    from automation_studio.resident_local_control import CONTROL_DEVICE_HEALTH_ADMISSION, ResidentLocalControlClient
    from automation_studio.resident_product_process import default_resident_state_dir

    class Sensors:
        provider_id = "test.isolated.health"

        def sample(self, *, now_ms):
            return {
                "schema": "device_telemetry_provider_snapshot_v0_1",
                "provider_id": self.provider_id,
                "provider_state": "OK",
                "source_generation": 1,
                "sampled_at_ms": now_ms,
                "components": [
                    {
                        "component_id": "ram",
                        "component_kind": "MEMORY",
                        "support": "SUPPORTED",
                        "metrics": [{"metric_id": "used_pct", "support": "SUPPORTED", "value": 20}],
                    },
                    {
                        "component_id": "gpu",
                        "component_kind": "GPU",
                        "support": "SUPPORTED",
                        "metrics": [
                            {"metric_id": "temperature_core_c", "support": "SUPPORTED", "value": 30},
                            {"metric_id": "vram_used_pct", "support": "SUPPORTED", "value": 20},
                        ],
                    },
                ],
            }

    owner = DeviceHealthBodyService(
        providers=(Sensors(),),
        policy=replace(DeviceHealthPolicy.default(), stale_after_ms=120_000),
        now_ms=lambda: int(time.time() * 1000),
    )
    owner.sample_if_due(force=True)
    original = ResidentLocalControlClient.request
    default_state = default_resident_state_dir().resolve(strict=False)

    def request(client, operation, payload=None):
        if operation == CONTROL_DEVICE_HEALTH_ADMISSION and client.state_dir == default_state:
            return {"ok": True, "result": owner.new_work_admission(**payload)}
        return original(client, operation, payload)

    monkeypatch.setattr(ResidentLocalControlClient, "request", request)
    return owner
