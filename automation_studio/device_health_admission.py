from __future__ import annotations

"""Stateless new-work admission over the existing DeviceHealthBodyService.

No sampling, retries, reservations, or permission grants. Partial sensor support
is explicit: host memory is required; GPU model/training loads also require all
reported GPUs' core temperature and VRAM pressure (device index mapping is not
assumed). Unsupported CPU/package and GPU/memory temperatures remain unknown.
Brain registries do not declare an execution device, so Brain admission covers
host pressure, not an assertion of complete accelerator/thermal coverage.
"""

import json
import time
from typing import Any, Mapping

WORKLOADS = frozenset({"brain_invoke", "model_materialization", "training", "continuous_visual"})
ADMISSION_SCHEMA = "device_health_new_work_admission_v0_1"


class DeviceHealthAdmissionError(RuntimeError):
    def __init__(self, decision: Mapping[str, Any]) -> None:
        self.decision = dict(decision)
        self.code = str(decision["reason"])
        super().__init__(json.dumps(self.decision, ensure_ascii=True, sort_keys=True))


def project_health_admission(snapshot: Mapping[str, Any], *, workload: str, device: str = "") -> dict[str, Any]:
    if not isinstance(workload, str) or workload not in WORKLOADS:
        raise ValueError("HEALTH_WORKLOAD_INVALID")
    if not isinstance(device, str) or len(device) > 128:
        raise ValueError("HEALTH_DEVICE_INVALID")
    state = str(snapshot.get("state", "UNKNOWN"))
    coverage = dict(snapshot.get("risk_coverage") or {})
    reasons = list(snapshot.get("reason_codes") or [])
    issues: list[str] = []
    requires_gpu = workload != "brain_invoke" and device.strip().lower() != "cpu"
    required = {"MEMORY": ("used_pct",)}
    if requires_gpu:
        required["GPU"] = ("temperature_core_c", "vram_used_pct")
    for kind, metric_ids in required.items():
        components = [c for c in snapshot.get("components", []) if c.get("component_kind") == kind]
        if not components:
            issues.append(f"{kind}:COMPONENT_UNSUPPORTED")
        for component in components:
            metrics = {m.get("metric_id"): m for m in component.get("metrics", [])}
            for metric_id in metric_ids:
                metric = metrics.get(metric_id, {})
                if metric.get("support") != "SUPPORTED" or metric.get("health_state", "UNKNOWN") == "UNKNOWN":
                    issues.append(f"{kind}:{component.get('component_id', '')}:{metric_id}:"
                                  f"{metric.get('support', 'UNSUPPORTED')}:{metric.get('reason', '')}")
    if snapshot.get("fresh") is not True:
        reason = "HEALTH_SENSOR_STALE"
    elif state not in {"HEALTHY", "ELEVATED"}:
        reason = f"HEALTH_STATE_{state}"
    elif issues or coverage.get("state") not in {"COMPLETE", "PARTIAL"}:
        reason = "HEALTH_REQUIRED_SUPPORT_UNAVAILABLE"
    else:
        reason = "HEALTH_ADMITTED_PARTIAL_COVERAGE" if coverage.get("state") == "PARTIAL" else "HEALTH_ADMITTED"
    admitted = reason.startswith("HEALTH_ADMITTED")
    return {
        "schema": ADMISSION_SCHEMA, "source": "DeviceHealthBodyService", "read_only": True,
        "workload": workload, "device": device, "admitted": admitted, "reason": reason,
        "source_reason_codes": reasons, "support_issues": issues, "state": state,
        "health_generation": snapshot.get("health_generation", 0),
        "sampled_at_ms": snapshot.get("sampled_at_ms", 0), "age_ms": snapshot.get("age_ms", 0),
        "fresh": snapshot.get("fresh") is True, "risk_coverage": coverage,
        "cooldown": dict(snapshot.get("cooldown") or {}),
        "expires_at_ms": int(snapshot.get("sampled_at_ms", 0)) + int(dict(snapshot.get("policy") or {}).get("stale_after_ms", 0)),
        "policy": "host_memory_required_gpu_load_requires_all_reported_gpu_core_temperature_and_vram_v0_1",
        "restores_execution_permission": False,
    }


def require_device_health_admission(*, workload: str, device: str = "", health_service: Any = None) -> dict[str, Any]:
    """Read the exact owner directly or through authenticated Resident control."""
    if not isinstance(workload, str) or workload not in WORKLOADS:
        raise ValueError("HEALTH_WORKLOAD_INVALID")
    try:
        if health_service is not None:
            decision = health_service.new_work_admission(workload=workload, device=device)
        else:
            from automation_studio.resident_local_control import CONTROL_DEVICE_HEALTH_ADMISSION, ResidentLocalControlClient
            from automation_studio.resident_product_process import default_resident_state_dir

            response = ResidentLocalControlClient(default_resident_state_dir(), timeout_s=0.5).request(
                CONTROL_DEVICE_HEALTH_ADMISSION, {"workload": workload, "device": device})
            if response.get("ok") is not True:
                raise RuntimeError(str(response.get("reason", "HEALTH_OWNER_UNAVAILABLE")))
            decision = dict(response["result"])
            # Never treat a delayed IPC reply as a renewable admission token.
            now = int(time.time() * 1000)
            if decision.get("admitted") is True and not int(decision.get("sampled_at_ms", 0)) <= now <= int(decision.get("expires_at_ms", 0)):
                decision = dict(decision, admitted=False, reason="HEALTH_SENSOR_STALE", fresh=False)
    except Exception as exc:
        raise DeviceHealthAdmissionError({"schema": ADMISSION_SCHEMA, "admitted": False,
            "reason": "HEALTH_OWNER_UNAVAILABLE", "source": "DeviceHealthBodyService",
            "workload": workload, "device": device, "detail": f"{type(exc).__name__}:{exc}"}) from exc
    if decision.get("schema") != ADMISSION_SCHEMA or decision.get("source") != "DeviceHealthBodyService" or decision.get("workload") != workload or decision.get("device") != device:
        raise DeviceHealthAdmissionError({"admitted": False, "reason": "HEALTH_ADMISSION_IDENTITY_INVALID"})
    if decision.get("admitted") is not True:
        raise DeviceHealthAdmissionError(decision)
    return decision
