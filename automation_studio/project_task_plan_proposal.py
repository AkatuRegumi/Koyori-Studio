"""B3 authoring seam: BE1 -> existing BE2/BE3/BE4 -> human -> B1 CAS.

The pending BE4 work is an unreviewed definition, never an EC3 agenda or a
RuntimePlan. This owner cannot execute, approve skills, or write memory.
"""
from copy import deepcopy
from dataclasses import dataclass, replace
import json
from pathlib import Path
import time
from uuid import uuid4

from jsonschema import Draft202012Validator

from automation_studio.brain_context_projection import (
    brain_source_fact_from_task_plan, create_brain_context_source_fact, project_brain_context,
)
from automation_studio.brain_intent_admission_routing import (
    BrainIntentAdmissionRouter, BrainIntentAdmissionScope, BrainIntentRoutePolicy,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskPolicy, TERMINAL_STATES
from automation_studio.project_task_plan import (
    TaskPlanError, _hash, _json, new_task_plan, validate_task_plan_draft,
)


PROPOSAL_SCHEMA = "project_task_plan_proposal_v1"
MAX_PROPOSAL_ITEMS = 8
MAX_SKILL_CHOICES = 20


def _binding_keys(items):
    return {(b["capability_id"], b["revision"]) for item in items if (b := item.get("skill_binding"))}


def _approved_entries(registry, keys):
    """Recheck exact selected versions, independently of search order or model visibility."""
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry

    if not keys:
        return {}
    snapshot = registry.synchronize(persist=False) if registry is not None else {"entries": []}
    entries = {(r["capability_id"], r["revision"]): LearnedCapabilityRegistryEntry.from_dict(r)
               for r in snapshot["entries"] if r["admission_state"] == "approved"
               and (r["capability_id"], r["revision"]) in keys}
    if keys != entries.keys():
        raise TaskPlanError("B3_SKILL_NOT_IN_APPROVED_CATALOG")
    for entry in entries.values():
        registry.resolve_exact_entry(entry, expected_registry_revision=snapshot["registry_revision"],
                                     expected_root=registry.root, persist=False)
    return entries


def validate_reviewed_bindings(registry, draft):
    _approved_entries(registry, _binding_keys(draft["items"]))


def task_plan_arguments_schema():
    """Semantic authoring data only; all document/envelope identities stay local."""
    text = {"type": "string", "maxLength": 2000}
    title = {"type": "string", "minLength": 1, "maxLength": 240}
    local_ref = {"type": "string", "minLength": 1, "maxLength": 64, "pattern": "\\S"}
    completion = {"type": "object", "required": ["kind"], "additionalProperties": False,
        "properties": {"kind": {"enum": ["MANUAL_REVIEW", "OBSERVATION_ONLY", "ACTION_VERIFIED",
            "SCENE_PREDICATE", "ACTION_THEN_SCENE"]}, "predicate": {"type": "object"}}}
    item = {"type": "object", "additionalProperties": False,
        "required": ["local_ref", "kind", "parent_ref", "title", "description", "dependencies", "completion"],
        "properties": {"local_ref": local_ref,
            "kind": {"enum": ["MILESTONE", "SUBTASK"]}, "parent_ref": {"type": "string", "maxLength": 64},
            "title": title, "description": text, "completion": completion,
            "dependencies": {"type": "array", "uniqueItems": True, "maxItems": MAX_PROPOSAL_ITEMS,
                "items": local_ref},
            "skill_binding": {"type": "object", "additionalProperties": False,
                "required": ["capability_id", "revision"], "properties": {
                    "capability_id": {"type": "string"}, "revision": {"type": "string"}}}}}
    return {"type": "object", "additionalProperties": False,
        "required": ["goal", "items", "explanation", "uncertainties"], "properties": {
            "goal": {"type": "object", "additionalProperties": False,
                "required": ["title", "description", "completion"], "properties": {
                    "title": title, "description": text, "completion": completion}},
            "items": {"type": "array", "minItems": 1, "maxItems": MAX_PROPOSAL_ITEMS, "items": item},
            "explanation": text, "uncertainties": {"type": "array", "maxItems": 8, "items": text}}}


@dataclass(frozen=True)
class TaskPlanProposal:
    proposal_id: str
    draft_json: str
    evidence_json: str
    work_ref: str

    @property
    def draft(self):
        return json.loads(self.draft_json)

    @property
    def evidence(self):
        return json.loads(self.evidence_json)


class ProjectTaskPlanProposalService:
    """One explicitly requested, cancellable authoring turn on the existing Host."""
    def __init__(self, service, host, *, current_project_id, registry=None,
                 evidence_dir=Path("runs/latest/task_plan_proposals"), now_ms=None):
        self.service, self.host = service, host
        self.current_project_id = current_project_id
        self.registry = registry
        self.evidence_dir = Path(evidence_dir)
        self.now_ms = now_ms or (lambda: int(time.time() * 1000))
        self.kernel = BrainTaskKernel()
        self.router = BrainIntentAdmissionRouter(BrainIntentRoutePolicy(
            allowed_intent_kinds=("PROPOSE_TASK_PLAN",),
            available_route_owners=("project.task_plan.review_candidate",)))
        self.session = self.request = self.proposal = None

    def approved_choices(self, goal="", *, base=None):
        if self.registry is None:
            return ()
        from automation_studio.learned_capability_registry import LearnedCapabilityRegistryQuery
        items = base["items"] if base else []
        phrases = [goal]
        if base:
            phrases.extend(row[k] for row in (base["goal"], *items) for k in ("title", "description"))
        result = self.registry.query(LearnedCapabilityRegistryQuery.create(
            "task.plan.authoring", allowed_admission_states=("approved",),
            semantic_terms=[s for s in phrases if s.strip()], max_results=MAX_SKILL_CHOICES,
        ), rank_semantic_terms=True, persist=False)
        keys = sorted(_binding_keys(items))
        keys.extend((m.entry.capability_id, m.entry.revision) for m in result.matches)
        keys = list(dict.fromkeys(keys))[:MAX_SKILL_CHOICES]
        checked = _approved_entries(self.registry, set(keys))
        return tuple({"capability_id": key[0], "revision": key[1], "display_name": checked[key].display_name}
                     for key in keys)

    def _scene_catalog(self):
        import re
        from automation_studio.koyori_project_context import ROLE_OBSERVATION_BLUEPRINT
        from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
        from automation_studio.project_observation_layer_stack import inspect_project_observation_layer_stack
        from automation_studio.unified_perception import SceneFactDemand, UnifiedPerceptionProfile

        context = self.service.context
        if ROLE_OBSERVATION_BLUEPRINT not in context.load().selections:
            return []
        path = context.require_resolved_path(ROLE_OBSERVATION_BLUEPRINT)
        stack = inspect_project_observation_layer_stack(self.service.manifest.manifest_path,
                                                       base_observation_path=path)
        plan = compile_saved_blueprint_product(path, observation_layer_paths=stack["layer_paths"]).plan
        rows = []
        for node in plan.nodes:
            if node.op != "scene_state_source" or not node.params.get("perception_profile"):
                continue
            profile = UnifiedPerceptionProfile.from_dict(node.params["perception_profile"])
            for obs in profile.observers:
                if not obs.enabled or not re.fullmatch(r"[\w.-]+", obs.observer_id):
                    continue
                for path, kind in SceneFactDemand.declared_paths(obs).items():
                    if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+", path):
                        rows.append(dict(scene_path=path, value_type=kind, observer_id=obs.observer_id))
        return rows

    def prepare_definition(self, goal="", *, base=None):
        """Bind a read-only authoring inventory to this project and selection."""
        self.baseline = base.payload if base is not None else None
        if self.baseline and len(self.baseline["items"]) > MAX_PROPOSAL_ITEMS:
            raise TaskPlanError("B3_PLAN_EXCEEDS_BOUNDED_PROPOSAL_ITEMS")
        self.context_revision = self.service.context.load().context_revision
        self.project_id = self.service.manifest.manifest.project_id
        self.selected_plan = self.service.selected()
        self.selected_hash = self.selected_plan.payload["content_hash"] if self.selected_plan else ""
        self._current()
        self.scene_catalog = self._scene_catalog()
        self.catalog = self.approved_choices(goal, base=self.baseline)
        self.template = deepcopy(self.baseline) if self.baseline else new_task_plan(self.project_id)
        self.existing_ids = {f"existing_{n}": row["item_id"] for n, row in
            enumerate(self.baseline["items"] if self.baseline else (), 1)}
        return {"arguments_schema": task_plan_arguments_schema(),
                "mode": "REVISE" if base is not None else "CREATE",
                "approved_skill_choices": list(self.catalog),
                "scene_path_catalog": deepcopy(self.scene_catalog), "execution_authorized": False,
                "rules": ["Propose a task-plan draft in the requested semantic JSON format, not a Blueprint or Typed Edit.",
                    "Use short meaningful local_ref values, e.g. prepare/check, not persistent IDs. parent_ref and dependencies refer only to this candidate's local_ref values; root parent_ref is empty.",
                    "When revising, keep the supplied existing_N aliases for retained steps. The local Owner assigns or retains all real item IDs after validation.",
                    "Keep descriptions, explanation and uncertainties concise within the bounded response budget; do not repeat the schema.",
                    "Only listed capability_id/revision pairs may be referenced; omit skill_binding if none apply.",
                    "For SCENE_PREDICATE or ACTION_THEN_SCENE use only scene_path_catalog paths or existing predicates. Otherwise use MANUAL_REVIEW and uncertainties.",
                    "Completion kinds are declarations, never evidence. Do not invent game mechanics, input keys or success facts."]}

    def prepare(self, goal, *, base=None):
        if self.session is not None:
            self.cancel()
        contract = create_brain_context_source_fact(kind="USER_CONTEXT", ref="project.task-plan.authoring",
            source_schema="project_task_plan_proposal_contract_v1", observed_at_ms=self.now_ms(),
            freshness="NOT_APPLICABLE", required=True, priority=100,
            summary="Propose an unreviewed TaskPlan definition. Only the user may edit and save it.",
            payload=self.prepare_definition(goal, base=base))
        facts = [contract]
        if base is not None:
            fact = brain_source_fact_from_task_plan(base)
            if fact.payload["omitted_items"] or any(i["omitted_dependencies"] for i in fact.payload["items"]):
                raise TaskPlanError("B3_PLAN_PROJECTION_INCOMPLETE")
            facts.append(self._local_plan_fact(base, fact))
        elif self.selected_plan is not None:
            facts.append(self._local_plan_fact(self.selected_plan, brain_source_fact_from_task_plan(self.selected_plan)))
        self.session = self.kernel.create_session(goal_ref="project.plan.goal." + uuid4().hex,
            goal_summary=goal, constraints=("Only propose a TaskPlan for explicit human editing/review. No execution or input authorization.",),
            policy=BrainTaskPolicy(max_turns=2, turn_ttl_ms=90_000), now_ms=self.now_ms())
        self.projection = project_brain_context(goal_ref=self.session.goal_ref, goal_summary=goal,
            source_facts=facts, constraints=self.session.constraints, now_ms=self.now_ms())
        self.request = self.kernel.begin_turn(self.session.session_id, self.projection, now_ms=self.now_ms())
        self.proposal = None
        return self.request

    def _local_plan_fact(self, plan, fact):
        """Keep B1 provenance, expose local aliases rather than item identities."""
        aliases = {row["item_id"]: f"existing_{n}" for n, row in enumerate(plan.payload["items"], 1)}
        payload = fact.payload
        for row in payload["items"]:
            row["local_ref"] = aliases[row.pop("item_id")]
            parent = row.pop("parent_id")
            row["parent_ref"] = aliases[parent] if parent else ""
            row["dependencies"] = [aliases[d["item_id"]] for d in row["dependencies"]]
        return replace(fact, payload_json=_json(payload), projection_content_hash=_hash(payload))

    def _materialize_items(self, items):
        """Resolve exact declared references; never infer a missing dependency."""
        refs = [row["local_ref"] for row in items]
        if len(set(refs)) != len(refs):
            raise TaskPlanError("B3_LOCAL_REFERENCE_DUPLICATE")
        for row in items:
            used = [*row["dependencies"], *([row["parent_ref"]] if row["parent_ref"] else [])]
            if any(ref not in refs for ref in used):
                raise TaskPlanError("B3_LOCAL_REFERENCE_UNKNOWN")
        identities = {ref: self.existing_ids.get(ref) or "item_" + uuid4().hex for ref in refs}
        result = []
        for row in items:
            item = deepcopy(row)
            item["item_id"] = identities[item.pop("local_ref")]
            parent = item.pop("parent_ref")
            item["parent_id"] = identities[parent] if parent else ""
            item["dependencies"] = [identities[ref] for ref in item["dependencies"]]
            result.append(item)
        return result, identities

    def _current(self):
        if (self.current_project_id() != self.project_id
            or self.service.context.load().context_revision != self.context_revision):
            raise TaskPlanError("B3_PROJECT_CONTEXT_CHANGED")
        selected = self.service.selected()
        if (selected.payload["content_hash"] if selected else "") != self.selected_hash:
            raise TaskPlanError("B3_BASE_PLAN_CHANGED")
        if self.baseline is not None:
            actual = self.service.load("task.plan." + self.baseline["plan_id"]).payload
            if actual["content_hash"] != self.baseline["content_hash"]:
                raise TaskPlanError("B3_BASE_PLAN_CHANGED")

    def materialize_arguments(self, args):
        if not Draft202012Validator(task_plan_arguments_schema()).is_valid(args):
            raise TaskPlanError("B3_PROPOSAL_SCHEMA_INVALID")
        items, identities = self._materialize_items(args["items"])
        draft = {**self.template, "goal": args["goal"], "items": items}
        self._validate_bindings(draft, model_owned=True)
        validate_task_plan_draft(draft)
        return draft, identities

    def check_review(self, draft):
        self._current()
        self._check_identity(draft)
        self._validate_bindings(draft)
        validate_task_plan_draft(draft)

    def _check_identity(self, draft):
        metadata = set(self.template) - {"goal", "items"}
        if any(draft.get(k) != self.template[k] for k in metadata) or set(draft) != set(self.template):
            raise TaskPlanError("B3_DRAFT_IDENTITY_CHANGED")

    def generate(self, provider_id, model_id, *, cloud_consent=False):
        request, session = self.request, self.session
        evidence = {"schema": PROPOSAL_SCHEMA, "request": request.to_dict(),
            "snapshot": self.projection.to_dict(), "provider_id": provider_id, "model_id": model_id,
            "project_id": self.project_id, "base_plan_hash": self.baseline["content_hash"] if self.baseline else "",
            "execution_authorized": False}
        try:
            result = self.host.invoke(self.projection, request, provider_id=provider_id, model_id=model_id,
                timeout_ms=90_000, cancel_event=session.cancellation_event, cloud_consent=cloud_consent)
            evidence["provider_result"] = result.to_dict()
            if session.cancellation_event.is_set(): raise TaskPlanError("B3_REQUEST_CANCELLED")
            self._current()
            if result.status != "COMPLETED" or result.response is None:
                raise TaskPlanError(f"{result.error_code or result.status}: {result.detail}")
            admission = self.router.admit(request, result.response,
                current_scope=BrainIntentAdmissionScope.from_request(request), now_ms=self.now_ms())
            evidence["admission"] = admission.to_dict()
            if not admission.admitted: raise TaskPlanError(admission.reason)
            args = dict(admission.ticket.arguments)
            draft, identities = self.materialize_arguments(args)
            self.kernel.accept_route_ticket(session.session_id, request, admission.ticket, now_ms=self.now_ms())
            work = next(w for w in session.pending_work() if w.route_ticket_id == admission.ticket.route_ticket_id)
            evidence.update(state="UNREVIEWED", candidate_hash=_hash(draft), explanation=args["explanation"],
                uncertainties=args["uncertainties"], draft=draft, local_ref_bindings=identities)
            proposal = TaskPlanProposal(request.request_id, _json(draft), _json(evidence), work.work_ref)
            self.proposal = proposal
            return proposal
        except (OSError, ValueError) as exc:
            evidence.update(state="REJECTED", reason=str(exc))
            if session.status not in TERMINAL_STATES:
                self.kernel.cancel(session.session_id, now_ms=self.now_ms())
            raise
        finally:
            self._write(request.request_id, evidence)

    def _validate_bindings(self, draft, *, model_owned=False):
        if model_owned:
            if not _binding_keys(draft["items"]) <= {(r["capability_id"], r["revision"]) for r in self.catalog}:
                raise TaskPlanError("B3_SKILL_NOT_IN_APPROVED_CATALOG")
            if self._scene_catalog() != self.scene_catalog:
                raise TaskPlanError("B3_PROJECT_CONTEXT_CHANGED")
            existing = [r["completion"] for r in ([self.baseline["goal"], *self.baseline["items"]] if self.baseline else [])]
            paths = {item["scene_path"] for item in self.scene_catalog}
            for row in [draft["goal"], *draft["items"]]:
                predicate = row["completion"].get("predicate", {})
                path = predicate.get("scene_path")
                if ("predicate" in row["completion"] and row["completion"] not in existing
                        and (not isinstance(path, str) or path not in paths)):
                    raise TaskPlanError("B3_SCENE_PATH_NOT_GROUNDED")
        validate_reviewed_bindings(self.registry, draft)

    def approve(self, proposal, draft, *, reviewed_hash):
        with self.kernel.transition_lock:
            if proposal is not self.proposal: raise TaskPlanError("B3_CANDIDATE_IDENTITY_MISMATCH")
            self._current()
            session = self.session
            self.kernel._check_budget(session, self.now_ms())
            work = session.outstanding_work[proposal.work_ref]
            if session.cancellation_event.is_set() or work.status != "PENDING":
                raise TaskPlanError("B3_CANDIDATE_NOT_REVIEWABLE")
            if reviewed_hash != _hash(draft): raise TaskPlanError("B3_REVIEWED_DRAFT_CHANGED")
            self._check_identity(draft)
            validate_task_plan_draft(draft)
            self._validate_bindings(draft)
            plan = self.service.save(draft, expected_revision=self.template["revision"],
                expected_content_hash=self.template["content_hash"])
            self.kernel.resolve_work(session.session_id, proposal.work_ref,
                resolution_ref="user.plan.saved." + plan.payload["content_hash"], now_ms=self.now_ms())
            self._write("review-" + proposal.proposal_id, {"decision": "APPROVED", "proposal_id": proposal.proposal_id,
                "candidate_hash": proposal.evidence["candidate_hash"], "reviewed_hash": reviewed_hash,
                "session_id": session.session_id, "turn_id": self.request.turn_id,
                "context_digest": self.request.context_digest, "reviewed_at_ms": self.now_ms(),
                "valid_until_ms": session.created_at_ms + session.policy.max_elapsed_ms,
                "base_revision": self.template["revision"], "base_content_hash": self.template["content_hash"],
                "project_id": self.project_id, "plan_id": plan.payload["plan_id"],
                "revision": plan.payload["revision"], "content_hash": plan.payload["content_hash"],
                "author": "USER", "approval": "DRAFT", "execution_authorized": False})
            return plan

    def reject(self):
        if self.proposal is not None:
            self.kernel.cancel(self.session.session_id, now_ms=self.now_ms())
            self._write("review-" + self.proposal.proposal_id, {"decision": "REJECTED",
                "proposal_id": self.proposal.proposal_id, "candidate_hash": self.proposal.evidence["candidate_hash"]})
            self.proposal = None

    def cancel(self):
        if self.session is not None:
            if self.session.status not in TERMINAL_STATES:
                self.kernel.cancel(self.session.session_id, now_ms=self.now_ms())
            self.host.cancel_session(self.session.session_id, reason="user_cancelled_plan_proposal")

    def _write(self, name, value):
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        with (self.evidence_dir / (name + ".json")).open("x", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
