from __future__ import annotations

"""Single-route reviewed consumer dispatch hub for Guided Teaching learning.

The hub owns no downstream truth.  It resolves the exact current GTL2 candidate
kind and delegates to exactly one registered reviewed-consumer route.  It never
fans one candidate out to multiple consumers.
"""

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.guided_teaching_verified_feedback_candidate_review import (
    GuidedTeachingVerifiedFeedbackCandidateReviewService,
)


GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_SCHEMA = (
    "guided_teaching_reviewed_consumer_dispatch_hub_v0_1"
)
GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_CONTRACT = (
    "exact_gtl2_candidate_kind_and_consumer_kind_to_exactly_one_registered_reviewed_consumer_dispatch_route_"
    "no_multi_consumer_fanout_no_downstream_truth_ownership_no_runtimeplan_runner_input_shell_mcp_authority_v0_1"
)


class GuidedTeachingReviewedConsumerDispatchHubError(ValueError):
    pass


def _text(value: Any, *, code: str) -> str:
    result = str(value or "").strip()
    if not result or len(result) > 2048 or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingReviewedConsumerDispatchHubError(code)
    return result


class GuidedTeachingReviewedConsumerDispatchHubService:
    """Route one exact reviewed candidate to one exact registered consumer."""

    def __init__(
        self,
        *,
        review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService,
        route_services: list[Any],
    ) -> None:
        if not isinstance(review_service, GuidedTeachingVerifiedFeedbackCandidateReviewService):
            raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_GTL2_REVIEW_SERVICE_REQUIRED")
        routes: dict[tuple[str, str], Any] = {}
        descriptors: list[dict[str, str]] = []
        for service in list(route_services or []):
            descriptor_fn = getattr(service, "route_descriptor", None)
            if not callable(descriptor_fn):
                raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_ROUTE_DESCRIPTOR_REQUIRED")
            descriptor = dict(descriptor_fn())
            candidate_kind = _text(descriptor.get("candidate_kind"), code="GTL4_HUB_CANDIDATE_KIND_REQUIRED")
            consumer_kind = _text(descriptor.get("consumer_kind"), code="GTL4_HUB_CONSUMER_KIND_REQUIRED")
            route = _text(descriptor.get("route"), code="GTL4_HUB_ROUTE_ID_REQUIRED")
            key = (candidate_kind, consumer_kind)
            if key in routes:
                raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_DUPLICATE_ROUTE_KEY")
            if not callable(getattr(service, "status", None)) or not callable(getattr(service, "snapshot", None)) or not callable(getattr(service, "dispatch", None)):
                raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_ROUTE_SERVICE_INTERFACE_REQUIRED")
            routes[key] = service
            descriptors.append({"candidate_kind": candidate_kind, "consumer_kind": consumer_kind, "route": route})
        if not routes:
            raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_AT_LEAST_ONE_ROUTE_REQUIRED")
        self._review = review_service
        self._routes = routes
        self._descriptors = sorted(descriptors, key=lambda item: (item["candidate_kind"], item["consumer_kind"]))

    def route_descriptor(self) -> dict[str, str]:
        raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_IS_NOT_A_LEAF_ROUTE")

    def status(self) -> dict[str, Any]:
        route_statuses: list[dict[str, Any]] = []
        available = True
        for descriptor in self._descriptors:
            service = self._routes[(descriptor["candidate_kind"], descriptor["consumer_kind"])]
            try:
                status = dict(service.status())
            except Exception as exc:
                status = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
            available = available and bool(status.get("available", False))
            route_statuses.append({**descriptor, "status": status})
        return {
            "schema": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_SCHEMA,
            "contract": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_CONTRACT,
            "available": available,
            "opened_consumer_route_count": len(self._descriptors),
            "opened_consumer_routes": deepcopy(self._descriptors),
            "route_statuses": route_statuses,
            "consumer_dispatch_authority": True,
            "exactly_one_route_per_candidate": True,
            "multi_consumer_fanout_authority": False,
            "downstream_truth_ownership": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_authority": False,
        }

    def _resolve(self, feedback_id: str, candidate_id: str) -> tuple[Any, dict[str, Any]]:
        review = self._review.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
        if review.get("found") is not True:
            raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_REVIEWED_CANDIDATE_NOT_FOUND")
        key = (
            str(review.get("candidate_kind", "") or ""),
            str(review.get("consumer_kind", "") or ""),
        )
        service = self._routes.get(key)
        if service is None:
            raise GuidedTeachingReviewedConsumerDispatchHubError("GTL4_HUB_CONSUMER_ROUTE_NOT_OPEN")
        return service, review

    def snapshot(self, *, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL4_HUB_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL4_HUB_CANDIDATE_ID_REQUIRED")
        service, _review = self._resolve(feedback_id, candidate_id)
        payload = dict(service.snapshot(feedback_id=feedback_id, candidate_id=candidate_id))
        payload["dispatch_hub_schema"] = GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_SCHEMA
        payload["dispatch_hub_single_route"] = True
        payload["multi_consumer_fanout_performed"] = False
        return payload

    def dispatch(
        self,
        *,
        feedback_id: str,
        candidate_id: str,
        expected_feedback_content_hash: str,
        expected_source_binding_hash: str,
        expected_review_revision: int,
    ) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL4_HUB_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL4_HUB_CANDIDATE_ID_REQUIRED")
        service, _review = self._resolve(feedback_id, candidate_id)
        result = dict(
            service.dispatch(
                feedback_id=feedback_id,
                candidate_id=candidate_id,
                expected_feedback_content_hash=expected_feedback_content_hash,
                expected_source_binding_hash=expected_source_binding_hash,
                expected_review_revision=expected_review_revision,
            )
        )
        result["dispatch_hub_schema"] = GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_SCHEMA
        result["dispatch_hub_single_route"] = True
        result["multi_consumer_fanout_performed"] = False
        return result


__all__ = [
    "GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_HUB_CONTRACT",
    "GuidedTeachingReviewedConsumerDispatchHubError",
    "GuidedTeachingReviewedConsumerDispatchHubService",
]
