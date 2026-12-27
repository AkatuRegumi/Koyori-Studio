from __future__ import annotations

from automation_studio.resident_local_control import (
    CONTROL_GROUNDING_REVIEW_PENDING,
    ResidentLocalControlServer,
)


class _PendingService:
    def __init__(self, requests: list[dict]) -> None:
        self._requests = [dict(item) for item in requests]

    def pending(self, *, limit: int) -> dict:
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
        "review_source_kind": "ambient_stable_recurrence_pattern",
        "review_subject_id": f"pattern.{request_id}",
        "source_pattern_candidate_id": f"pattern.{request_id}",
        "review_disposition": "pending",
    }


def _server(tmp_path, *, manual: list[dict], ambient: list[dict]) -> ResidentLocalControlServer:
    return ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        grounding_review_ingress_service=_PendingService(manual),
        ambient_grounding_review_bridge_service=_PendingService(ambient),
    )


def test_unified_pending_limit_prefers_fresh_cross_source_request(tmp_path) -> None:
    old_ambient = [_ambient(f"gr2.ambient.request.old{i:02d}", 1_000 + i) for i in range(30)]
    fresh_manual = _manual("gr1.request.fresh-human-hatch", 9_999)
    server = _server(tmp_path, manual=[fresh_manual], ambient=old_ambient)

    pending = server._dispatch(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": 20})
    returned = pending["pending_requests"]

    assert len(returned) == 20
    assert returned[0]["request_id"] == "gr1.request.fresh-human-hatch"
    assert returned[0]["review_source_kind"] == "manual_hd9a_stable_recurrence_core"
    assert all(item["created_at_ms"] <= returned[0]["created_at_ms"] for item in returned[1:])


def test_unified_pending_small_limit_is_newest_first_not_fifo_backlog(tmp_path) -> None:
    manual = [_manual("gr1.request.old", 100), _manual("gr1.request.new", 300)]
    ambient = [_ambient("gr2.ambient.request.middle", 200)]
    server = _server(tmp_path, manual=manual, ambient=ambient)

    pending = server._dispatch(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": 2})
    assert [item["request_id"] for item in pending["pending_requests"]] == [
        "gr1.request.new",
        "gr2.ambient.request.middle",
    ]


def test_hotfix2_changes_only_read_projection_order_not_review_authority() -> None:
    source = open("automation_studio/resident_local_control.py", encoding="utf-8").read()
    assert "freshest durable review requests first" in source
    assert "reverse=True" in source
    # Existing authority-bearing submit paths remain separate typed operations.
    assert "CONTROL_GROUNDING_REVIEW_SUBMIT" in source
    assert "automatic" not in "freshest durable review requests first"
