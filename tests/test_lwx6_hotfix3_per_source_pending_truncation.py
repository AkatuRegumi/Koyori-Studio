from __future__ import annotations

from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
    AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA,
    REQUEST_PENDING as AMBIENT_PENDING,
    ResidentAmbientGroundingReviewBridgeService,
)
from automation_studio.resident_grounding_review_ingress import (
    GROUNDING_REVIEW_INGRESS_CONTRACT,
    GROUNDING_REVIEW_INGRESS_SCHEMA,
    REQUEST_PENDING as MANUAL_PENDING,
    ResidentGroundingReviewIngressService,
)
from automation_studio.resident_local_control import (
    CONTROL_GROUNDING_REVIEW_PENDING,
    ResidentLocalControlServer,
)


class _FifoPendingService:
    """Models the pre-Hotfix3 source projection: slice before unified merge."""

    def __init__(self, requests: list[dict]) -> None:
        self._requests = [dict(item) for item in requests]
        self.limits: list[int] = []

    def pending(self, *, limit: int) -> dict:
        self.limits.append(int(limit))
        items = self._requests[: max(1, int(limit))]
        return {
            "pending_requests": items,
            "pending_request_count": len(self._requests),
            "returned_request_count": len(items),
        }


def _manual(request_id: str, created_at_ms: int) -> dict:
    return {
        "request_id": request_id,
        "created_at_ms": created_at_ms,
        "state": MANUAL_PENDING,
        "review_source_kind": "manual_hd9a_stable_recurrence_core",
        "review_items": [
            {
                "stable_recurrence_core_candidate_id": f"core.{request_id}",
                "review_disposition": "pending",
            }
        ],
    }


def _ambient(request_id: str, created_at_ms: int) -> dict:
    return {
        "request_id": request_id,
        "created_at_ms": created_at_ms,
        "state": AMBIENT_PENDING,
        "review_source_kind": "ambient_stable_recurrence_pattern",
        "review_subject_id": f"pattern.{request_id}",
        "source_pattern_candidate_id": f"pattern.{request_id}",
        "review_disposition": "pending",
    }


def test_unified_read_expands_each_source_before_applying_caller_limit(tmp_path) -> None:
    # This is the exact field failure exposed by the Windows graduation: if the
    # Manual service has >20 unresolved rows and returns FIFO, a newly committed
    # Human request sits outside its first 20 and never reaches Hotfix2's global
    # newest-first merge.
    old_manual = [_manual(f"gr1.request.old{i:02d}", 1_000 + i) for i in range(35)]
    fresh = _manual("gr1.request.fresh-human-hatch", 99_999)
    manual = _FifoPendingService(old_manual + [fresh])
    ambient = _FifoPendingService([_ambient(f"gr2.ambient.request.old{i:02d}", 2_000 + i) for i in range(8)])
    server = ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        grounding_review_ingress_service=manual,
        ambient_grounding_review_bridge_service=ambient,
    )

    pending = server._dispatch(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": 20})

    assert manual.limits == [100]
    assert ambient.limits == [100]
    assert pending["pending_requests"][0]["request_id"] == "gr1.request.fresh-human-hatch"
    assert len(pending["pending_requests"]) == 20


def test_manual_source_pending_slices_after_newest_first_ordering(tmp_path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "manual")
    old = [_manual(f"gr1.request.old{i:03d}", 10_000 + i) for i in range(120)]
    fresh = _manual("gr1.request.fresh-human-hatch", 999_999)
    service._write_state(
        {
            "schema": GROUNDING_REVIEW_INGRESS_SCHEMA,
            "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
            "revision": 1,
            "requests": old + [fresh],
        }
    )

    pending = service.pending(limit=20)
    assert pending["pending_request_count"] == 121
    assert len(pending["pending_requests"]) == 20
    assert pending["pending_requests"][0]["request_id"] == "gr1.request.fresh-human-hatch"


def test_ambient_source_pending_slices_after_newest_first_ordering(tmp_path) -> None:
    service = ResidentAmbientGroundingReviewBridgeService(tmp_path / "ambient")
    old = [_ambient(f"gr2.ambient.request.old{i:03d}", 20_000 + i) for i in range(120)]
    fresh = _ambient("gr2.ambient.request.fresh", 999_999)
    service._write_state(
        {
            "schema": AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA,
            "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
            "revision": 1,
            "requests": old + [fresh],
        }
    )

    pending = service.pending(limit=20)
    assert pending["pending_request_count"] == 121
    assert len(pending["pending_requests"]) == 20
    assert pending["pending_requests"][0]["request_id"] == "gr2.ambient.request.fresh"
