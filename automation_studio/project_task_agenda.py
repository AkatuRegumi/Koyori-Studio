"""B2 product handoff: saved definition -> existing BE4/EC3 -> owner evidence.

Project-indexed historical completion evidence, never persistent execution authority.
EC3 remains the state owner; this adapter binds its completion calls to the
selected Plan revision and the original observation/Canonical/user owners.
"""
from hashlib import sha256
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4

from automation_studio.brain_hierarchical_agenda import BrainHierarchicalAgendaKernel
from automation_studio.brain_task_session import BrainTaskKernel, TERMINAL_STATES
from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanError, _hash, _json
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry, KoyoriProjectAssetLocator, KoyoriProjectStableIdentity)
from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
from automation_studio.scene_state_source import project_scene_state_age_validity
from automation_studio.learned_capability_semantic_contract import normalize_scene_state_predicate
from automation_studio.scene_state_postcondition_verification import read_scene_path
from automation_studio.semantic_composition_planner import scene_state_satisfies_predicate
from automation_studio.action_effect_verification import (
    canonical_effect_classification,
    causal_verdict_matches,
    terminal_receipt_truth,
    _evidence_hash,
)
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text

HISTORY_SCHEMA = "koyori_task_completion_history_v1"
_EFFECT_STATES = frozenset({"VERIFIED", "REJECTED", "UNVERIFIED", "UNKNOWN"})
FACT_HISTORICAL_VERIFIED_RETAINED = "HISTORICAL_VERIFIED_RETAINED"
FACT_WORLD_STATE_REGRESSED = "WORLD_STATE_REGRESSED"
FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED = "RECONCILED_ALREADY_APPLIED"
FACT_UNCERTAIN_ACTION_RETRY_ALLOWED = "RECONCILED_NOT_APPLIED_RETRY_ALLOWED"
FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM = "MANUAL_CONFIRM_REQUIRED_UNKNOWN_SIDE_EFFECT"
MANUAL_HOLD = "B2_MANUAL_CONFIRMATION_REQUIRED_UNKNOWN_SIDE_EFFECT"
RECONCILIATION_REVERSIBILITY_POLICIES = frozenset({
    "AT_MOST_ONCE",
    "IDEMPOTENT",
    "RETRY_IF_CONFIRMED_UNAPPLIED",
})


def _item_reconciliation_policy(item):
    params = item.get("parameters") if isinstance(item.get("parameters"), dict) else {}
    raw = params.get("reconciliation_policy")
    if raw is None:
        return {
            "reversibility": "AT_MOST_ONCE",
            "max_reconcile_retries": 0,
            "in_progress_scene_path": "",
            "reconcile_wait_ms": 0,
            "negative_proof_predicate": None,
        }
    if not isinstance(raw, dict):
        raise TaskPlanError("B2_RECONCILIATION_POLICY_INVALID")
    rev = str(raw.get("reversibility", "AT_MOST_ONCE") or "AT_MOST_ONCE").strip().upper()
    if rev not in RECONCILIATION_REVERSIBILITY_POLICIES:
        raise TaskPlanError("B2_RECONCILIATION_REVERSIBILITY_INVALID")
    default_retries = 0 if rev == "AT_MOST_ONCE" else 1
    raw_retries = raw.get("max_reconcile_retries", default_retries)
    if type(raw_retries) is not int or not (0 <= raw_retries <= 2):
        raise TaskPlanError("B2_RECONCILIATION_RETRY_BUDGET_INVALID")
    if rev == "AT_MOST_ONCE" and raw_retries > 0:
        raise TaskPlanError("B2_AT_MOST_ONCE_FORBIDS_AUTOMATIC_RETRY")
    raw_wait = raw.get("reconcile_wait_ms", 0)
    if type(raw_wait) is not int or not (0 <= raw_wait <= 5000):
        raise TaskPlanError("B2_RECONCILIATION_WAIT_INVALID")
    in_prog = str(raw.get("in_progress_scene_path", "") or "").strip()
    neg_raw = raw.get("negative_proof_predicate")
    neg_pred = normalize_scene_state_predicate(neg_raw) if neg_raw is not None else None
    return {
        "reversibility": rev,
        "max_reconcile_retries": raw_retries,
        "in_progress_scene_path": in_prog,
        "reconcile_wait_ms": raw_wait,
        "negative_proof_predicate": neg_pred,
    }


def _resolution_ref(evidence):
    return "b2.evidence." + sha256(_json(evidence).encode()).hexdigest()


def _predicate_matches_contract(declaration, contract):
    if not isinstance(contract, dict):
        return False
    expected = normalize_scene_state_predicate(declaration)
    try:
        actual = normalize_scene_state_predicate({
            "scene_path": contract.get("scene_path"),
            "operator": contract.get("operator"),
            "expected": deepcopy(contract.get("expected")),
            "require_fresh": contract.get("require_fresh", True),
            "scope": contract.get("scope", "scene"),
        })
    except (ValueError, TypeError):
        return False
    return (
        actual.scene_path == expected.scene_path
        and actual.operator == expected.operator
        and actual.expected == expected.expected
        and actual.scope == expected.scope
    )


class ProjectTaskAgenda:
    def __init__(self, plan_service: ProjectTaskPlanService, *, observation_supplier=None,
                 selected_plan_supplier=None, application_service=None,
                 practice_session_service=None, registry_repository=None, host=None):
        self.plan_service = plan_service
        self.plan_supplier = selected_plan_supplier or plan_service.selected
        plan = self.plan_supplier()
        if plan is None: raise TaskPlanError("B2_SAVED_SELECTED_PLAN_REQUIRED")
        self.definition = plan.payload
        self.observation_supplier = observation_supplier
        self.application_service = application_service
        self.practice_session_service = practice_session_service
        self.registry_repository = registry_repository
        self.host = host
        self.kernel = BrainTaskKernel()
        self.ec3 = BrainHierarchicalAgendaKernel(self.kernel)
        self.session = self.kernel.create_session(goal_ref=self.definition["plan_id"],
            goal_summary=self.definition["goal"]["title"], constraints=("No automatic execution or completion claims.",))
        self.agenda = self.ec3.create_agenda(session_id=self.session.session_id,
            goal_title=self.definition["goal"]["title"], goal_summary=self.definition["goal"]["description"])
        remaining = list(self.definition["items"])
        while remaining:
            ready = [i for i in remaining if (not i["parent_id"] or i["parent_id"] in self.agenda.items)
                     and all(d in self.agenda.items for d in i["dependencies"])]
            if not ready: raise TaskPlanError("B2_EC3_IMPORT_DEPENDENCY_CYCLE")
            for i in ready:
                self.ec3.add_item(self.agenda.agenda_id, item_ref=i["item_id"], item_kind=i["kind"],
                    parent_ref=i["parent_id"] or self.agenda.root_item_ref, title=i["title"],
                    summary=i["description"], dependency_refs=i["dependencies"])
                remaining.remove(i)
        self.active_item = ""
        self.practice_session_id = ""
        self.practice_stop_reason = ""
        self.armed_item = ""
        self.pending_run = None
        self.observing = False
        self.details = {}
        self._history_revision = 0
        self._history_records = []
        self._history_error = ""
        self.history_status = "NEW"
        self.history_reason = "B2_NO_HISTORY_FOR_CURRENT_PLAN"
        self.restored_items = set()
        self.regressed_items = set()
        self.historical_achievements = {}
        self.manual_confirmation_items = {}
        self._single_retries = {}
        self._reconcile_retries = {}
        self.reconciliation_log = []
        self._reported_outcomes = {}
        self._restore_history()

    def _history_identity(self):
        d = self.definition
        return {"project_id": d["project_id"], "plan_id": d["plan_id"],
            "plan_revision": d["revision"], "plan_content_hash": d["content_hash"]}

    def _history_asset_id(self):
        return "task.history." + self.definition["plan_id"] + "." + self.definition["content_hash"][7:]

    def _validate_completion_record(self, record):
        if not isinstance(record, dict) or set(record) != {"item_id", "completed_at_ms", "evidence", "resolution_ref"}:
            raise TaskPlanError("B2_HISTORY_RECORD_INVALID")
        item = next((i for i in self.definition["items"] if i["item_id"] == record["item_id"]), None)
        if item is None or item["kind"] != "SUBTASK": raise TaskPlanError("B2_HISTORY_ITEM_MISMATCH")
        if type(record["completed_at_ms"]) is not int or record["completed_at_ms"] <= 0:
            raise TaskPlanError("B2_HISTORY_COMPLETION_TIME_INVALID")
        evidence = record["evidence"]
        if (not isinstance(evidence, dict) or evidence.get("kind") != item["completion"]["kind"]
                or evidence.get("project_id") != self.definition["project_id"]
                or evidence.get("plan_hash") != self.definition["content_hash"]
                or evidence.get("item_id") != record["item_id"]
                or record["resolution_ref"] != _resolution_ref(evidence)):
            raise TaskPlanError("B2_HISTORY_EVIDENCE_IDENTITY_MISMATCH")
        kind = evidence["kind"]
        if evidence.get("decision") == "MARK_APPLIED":
            source = evidence.get("uncertain_action")
            self._validate_hold(item, source)
            if (evidence.get("actor") != "USER" or not isinstance(evidence.get("note"), str)
                    or not evidence["note"].strip() or evidence.get("verified_learning_eligible") is not False
                    or not terminal_receipt_truth(source["canonical_receipt"])["body_clean"]
                    or evidence.get("effect_classification") != "UNKNOWN"
                    or evidence.get("run_id") != source["run_id"]
                    or evidence.get("receipt_hash") != source["receipt_hash"]):
                raise TaskPlanError("B2_HISTORY_MANUAL_RESOLUTION_INVALID")
        elif evidence.get("reconciliation_outcome") == FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED:
            self._validate_reconciled_evidence_record(item, evidence)
        elif kind == "MANUAL_REVIEW":
            if (evidence.get("actor") != "USER" or not isinstance(evidence.get("note"), str)
                    or not evidence["note"].strip()
                    or not re.fullmatch(r"manual\.review\.[0-9a-f]{32}", str(evidence.get("review_id", "")))):
                raise TaskPlanError("B2_HISTORY_EXPLICIT_REVIEW_REQUIRED")
        elif kind == "SCENE_PREDICATE" and "canonical_receipt" in evidence:
            self._validate_canonical_evidence_record(item, evidence)
        elif kind in {"OBSERVATION_ONLY", "SCENE_PREDICATE"}:
            if evidence.get("source") != "Resident.observe_fresh_once":
                raise TaskPlanError("B2_HISTORY_OBSERVATION_OWNER_REQUIRED")
            scene, timing = evidence.get("scene_state", {}), evidence.get("timing", {})
            if not isinstance(scene, dict) or not isinstance(timing, dict):
                raise TaskPlanError("B2_HISTORY_OBSERVATION_INVALID")
            # Verify the saved observation at its original validation instant.
            # Never publish it as a fresh observation in this new session.
            if type(timing.get("now_ms")) not in (int, float):
                raise TaskPlanError("B2_HISTORY_OBSERVATION_TIMING_REQUIRED")
            self._fresh(scene, now_ms=timing["now_ms"])
            if (evidence.get("frame_id") != scene.get("frame_id")
                    or evidence.get("source_identity") != scene.get("perception", {}).get("frame_manifest", {})):
                raise TaskPlanError("B2_HISTORY_OBSERVATION_IDENTITY_MISMATCH")
            if kind == "SCENE_PREDICATE": self._predicate(scene, item["completion"]["predicate"], verified_timing=timing)
        else:
            self._validate_canonical_evidence_record(item, evidence)

    @classmethod
    def _validate_reconciled_evidence_record(cls, item, evidence):
        kind = item["completion"]["kind"]
        if kind not in {"ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
            raise TaskPlanError("B2_RECONCILED_PREDICATE_KIND_REQUIRED")
        receipt = evidence.get("canonical_receipt", {})
        if not isinstance(receipt, dict) or receipt.get("runner_started") is not True:
            raise TaskPlanError("B2_RECONCILED_CANONICAL_RECEIPT_INVALID")
        truth = terminal_receipt_truth(receipt)
        if (receipt.get("run_id") != evidence.get("run_id")
                or _hash(receipt) != evidence.get("receipt_hash")
                or receipt.get("source_blueprint_sha256") != evidence.get("source_sha256")
                or not (truth["canonical_terminal"] and truth["body_clean"])
                or truth.get("retry_safe") is not False):
            raise TaskPlanError("B2_RECONCILED_TERMINAL_TRUTH_INVALID")
        if evidence.get("verified_learning_eligible") is not False:
            raise TaskPlanError("B2_RECONCILED_LEARNING_ELIGIBILITY_FORBIDDEN")
        scene = evidence.get("reconciliation_scene", {})
        timing = evidence.get("reconciliation_timing", {})
        if (not isinstance(scene, dict) or not isinstance(timing, dict)
                or evidence.get("reconciliation_scene_hash") != _evidence_hash(scene)
                or type(timing.get("now_ms")) not in (int, float)):
            raise TaskPlanError("B2_RECONCILED_SCENE_EVIDENCE_INVALID")
        cls._fresh(scene, now_ms=timing["now_ms"])
        manifest = (scene.get("perception") or {}).get("frame_manifest") or {}
        run_started = receipt.get("run_started_monotonic")
        cap_mono = manifest.get("captured_at_monotonic")
        if not (type(run_started) in (int, float) and type(cap_mono) in (int, float)
                and cap_mono > run_started > 0):
            raise TaskPlanError("B2_RECONCILED_SCENE_PRECEDES_ACTION")
        cls._predicate(scene, item["completion"]["predicate"], verified_timing=timing)
        return truth

    @classmethod
    def _validate_canonical_evidence_record(cls, item, evidence):
        kind = item["completion"]["kind"]
        receipt = evidence.get("canonical_receipt", {})
        if not isinstance(receipt, dict):
            raise TaskPlanError("B2_HISTORY_CANONICAL_RECEIPT_INVALID")
        post = evidence.get("postcondition_verification")
        if post is not None:
            if (not isinstance(post, dict)
                    or not isinstance(post.get("causal_verification"), dict)
                    or not isinstance(post.get("verification_contract"), dict)
                    or post.get("observed") is not True
                    or post.get("fresh_observation") is not True
                    or post.get("source_run_id") != receipt.get("run_id")):
                raise TaskPlanError("B2_HISTORY_POSTCONDITION_INCOMPLETE")
            if _hash(post) != evidence.get("postcondition_verification_hash"):
                raise TaskPlanError("B2_HISTORY_POSTCONDITION_HASH_MISMATCH")
        truth = terminal_receipt_truth(receipt, postcondition_verification=post)
        if (receipt.get("run_id") != evidence.get("run_id") or _hash(receipt) != evidence.get("receipt_hash")
                or receipt.get("source_blueprint_sha256") != evidence.get("source_sha256")
                or not (truth["canonical_terminal"] and truth["execution_succeeded"]
                    and truth["body_clean"] and truth["effect_state"] == "VERIFIED")):
            raise TaskPlanError("B2_HISTORY_CANONICAL_VERIFIED_EVIDENCE_REQUIRED")
        proof = (post.get("causal_verification", {}) if post is not None
                 else receipt.get("semantic_verification", {}).get("causal_verification", {}))
        if post is not None:
            before_timing = proof.get("before_timing", {})
            after_timing = proof.get("after_timing", {})
            if (not isinstance(before_timing, dict) or before_timing.get("is_current") is not True
                    or not isinstance(after_timing, dict) or after_timing.get("is_current") is not True):
                raise TaskPlanError("B2_HISTORY_CAUSAL_TIMING_NOT_CURRENT")
        if kind in {"ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
            after = evidence.get("after_scene", {})
            if not isinstance(after, dict) or proof.get("after_scene_hash") != _evidence_hash(after):
                raise TaskPlanError("B2_HISTORY_CAUSAL_AFTER_MISMATCH")
            if post is not None:
                if _evidence_hash(post.get("scene_state", {})) != proof.get("after_scene_hash"):
                    raise TaskPlanError("B2_HISTORY_POSTCONDITION_SCENE_MISMATCH")
                if not _predicate_matches_contract(item["completion"]["predicate"], post.get("verification_contract")):
                    raise TaskPlanError("B2_HISTORY_POSTCONDITION_CONTRACT_MISMATCH")
            cls._predicate(after, item["completion"]["predicate"], verified_timing=proof.get("after_timing", {}))
        if item.get("skill_binding"):
            binding = item["skill_binding"]
            bound = evidence.get("bound_capability")
            expected_key = f"{binding['capability_id']}@{binding['revision']}"
            if (not isinstance(bound, dict)
                    or bound.get("capability_id") != binding["capability_id"]
                    or bound.get("revision") != binding["revision"]
                    or bound.get("entry_key") != expected_key
                    or not str(bound.get("content_hash", "")).strip()
                    or not str(bound.get("registry_revision", "")).strip()
                    or not str(bound.get("blueprint_sha256", "")).strip()):
                raise TaskPlanError("B2_HISTORY_SKILL_BINDING_EVIDENCE_MISMATCH")
            if (not str(evidence.get("practice_session_id", "")).strip()
                    or not str(evidence.get("practice_episode_id", "")).strip()):
                raise TaskPlanError("B2_HISTORY_PRACTICE_LINKAGE_REQUIRED")
        return truth

    def _validate_hold(self, item, hold):
        policy = _item_reconciliation_policy(item)
        fields = {"item_id", "plan_content_hash", "reversibility", "reason", "recorded_at_ms",
                  "requires_human_confirmation", "run_id", "receipt_hash", "canonical_receipt",
                  "practice_session_id", "practice_episode_id", "practice_episode_hash", "retry_count"}
        if (not isinstance(hold, dict) or set(hold) != fields or item["kind"] != "SUBTASK"
                or item["completion"]["kind"] not in {"ACTION_VERIFIED", "ACTION_THEN_SCENE", "SCENE_PREDICATE"}
                or hold["item_id"] != item["item_id"] or hold["plan_content_hash"] != self.definition["content_hash"]
                or hold["reversibility"] != policy["reversibility"]
                or type(hold["recorded_at_ms"]) is not int or hold["recorded_at_ms"] <= 0
                or type(hold["retry_count"]) is not int
                or not 0 <= hold["retry_count"] <= policy["max_reconcile_retries"]
                or hold["requires_human_confirmation"] is not True
                or any(not isinstance(hold[k], str) or not hold[k].strip()
                       for k in ("reason", "run_id", "practice_session_id", "practice_episode_id", "practice_episode_hash"))):
            raise TaskPlanError("B2_HISTORY_UNRESOLVED_ACTION_INVALID")
        receipt = hold["canonical_receipt"]
        if (not isinstance(receipt, dict) or receipt.get("run_id") != hold["run_id"]
                or receipt.get("runner_started") is not True or _hash(receipt) != hold["receipt_hash"]
                or not terminal_receipt_truth(receipt)["canonical_terminal"]):
            raise TaskPlanError("B2_HISTORY_UNRESOLVED_RECEIPT_INVALID")

    def _read_history(self, index):
        entry = next((a for a in index.assets if a.asset_id == self._history_asset_id()), None)
        if entry is None: return {**self._history_identity(), "schema": HISTORY_SCHEMA, "revision": 0, "records": []}
        resolution = KoyoriProjectAssetResolver(self.plan_service.index).resolve_asset(entry.asset_id)
        if resolution.status != "RESOLVED" or not resolution.exact_identity_verified:
            raise TaskPlanError("B2_HISTORY_RESOURCE_" + resolution.status)
        raw = Path(resolution.resolved_path).read_bytes()
        if "sha256:" + sha256(raw).hexdigest() != entry.fingerprint.get("sha256"):
            raise TaskPlanError("B2_HISTORY_FINGERPRINT_MISMATCH")
        d = json.loads(raw)
        identity = self._history_identity()
        if (not isinstance(d, dict) or set(d) - {"reconciliation", "unresolved_side_effects", "single_retries"}
                != {*identity, "schema", "revision", "records"} or d["schema"] != HISTORY_SCHEMA
                or any(d.get(k) != v for k, v in identity.items())
                or type(d["plan_revision"]) is not int or entry.ownership != "internal"
                or entry.authority != HISTORY_SCHEMA or entry.asset_kind != "task.completion_history"
                or dict(entry.stable_identity.identity) != identity):
            raise TaskPlanError("B2_HISTORY_PLAN_IDENTITY_MISMATCH")
        if type(d["revision"]) is not int or d["revision"] < 1 or not isinstance(d["records"], list):
            raise TaskPlanError("B2_HISTORY_REVISION_INVALID")
        seen = set()
        for record in d["records"]:
            self._validate_completion_record(record)
            if record["item_id"] in seen: raise TaskPlanError("B2_HISTORY_DUPLICATE_ITEM")
            item = next(i for i in self.definition["items"] if i["item_id"] == record["item_id"])
            if any(dep not in seen for dep in item["dependencies"]):
                raise TaskPlanError("B2_HISTORY_DEPENDENCY_EVIDENCE_MISSING")
            seen.add(record["item_id"])
        reports = d.get("reconciliation", {})
        if (not isinstance(reports, dict)
                or not reports.keys() <= {i["item_id"] for i in self.definition["items"] if i["kind"] == "SUBTASK"}
                or any(value not in (FACT_HISTORICAL_VERIFIED_RETAINED, FACT_WORLD_STATE_REGRESSED,
                    FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM, FACT_UNCERTAIN_ACTION_RETRY_ALLOWED,
                    FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED) for value in reports.values())):
            raise TaskPlanError("B2_HISTORY_RECONCILIATION_INVALID")
        items = {i["item_id"]: i for i in self.definition["items"]}
        holds, retries = d.get("unresolved_side_effects", {}), d.get("single_retries", {})
        if (not isinstance(holds, dict) or not isinstance(retries, dict) or holds.keys() & retries.keys()
                or not (holds.keys() | retries.keys()) <= items.keys()
                or any(not set(items[k]["dependencies"]) <= seen for k in (*holds, *retries))):
            raise TaskPlanError("B2_HISTORY_UNRESOLVED_ITEMS_INVALID")
        for key, hold in holds.items():
            self._validate_hold(items[key], hold)
        for key, decision in retries.items():
            if (not isinstance(decision, dict) or set(decision) != {"source", "actor", "decision", "note", "decided_at_ms"}
                    or type(decision["decided_at_ms"]) is not int or decision["decided_at_ms"] <= 0
                    or not isinstance(decision["note"], str) or not decision["note"].strip()
                    or (decision["actor"], decision["decision"]) not in (
                        ("USER", "ALLOW_SINGLE_RETRY"), ("Resident", FACT_UNCERTAIN_ACTION_RETRY_ALLOWED))):
                raise TaskPlanError("B2_HISTORY_RETRY_DECISION_INVALID")
            self._validate_hold(items[key], decision["source"])
            if not terminal_receipt_truth(decision["source"]["canonical_receipt"])["body_clean"]:
                raise TaskPlanError("B2_TERMINAL_RELEASE_UNCONFIRMED")
            if decision["actor"] == "Resident" and (decision["source"]["reversibility"] == "AT_MOST_ONCE"
                    or not 1 <= decision["source"]["retry_count"] <= _item_reconciliation_policy(items[key])["max_reconcile_retries"]):
                raise TaskPlanError("B2_AT_MOST_ONCE_FORBIDS_AUTOMATIC_RETRY")
        return d

    def _restore_history(self):
        try:
            index = self.plan_service.index.load().index
            data = self._read_history(index)
            self._history_revision = data["revision"]
            self._history_records = data["records"]
            self._reported_outcomes = data.get("reconciliation", {})
            self.manual_confirmation_items = data.get("unresolved_side_effects", {})
            self._single_retries = data.get("single_retries", {})
            self._reconcile_retries = {k: v["retry_count"] for k, v in self.manual_confirmation_items.items()}
            # Validate all records before applying any historical completion.
            for record in self._history_records:
                item_id = record["item_id"]
                self.ec3.start_item(self.agenda.agenda_id, item_id)
                self.ec3.complete_item(self.agenda.agenda_id, item_id, resolution_ref=record["resolution_ref"],
                    historical_completed_at_ms=record["completed_at_ms"])
                self.restored_items.add(item_id)
                self.historical_achievements[item_id] = deepcopy(record)
                self.details[item_id] = {"reason": "B2_HISTORICAL_COMPLETION_RESTORED", **deepcopy(record),
                    "current_condition_satisfied": None, "execution_authorized": False}
            for item_id, hold in self.manual_confirmation_items.items():
                self.details[item_id] = {"reason": MANUAL_HOLD, "manual_confirmation_required": True,
                                         "run_id": hold["run_id"], "effect_classification": "UNKNOWN"}
            for item_id in (self.manual_confirmation_items.keys() | self._single_retries.keys()) & self.restored_items:
                # A repair may itself be interrupted. Retain the historical achievement,
                # but do not let it make the unfinished repair look complete.
                self.ec3.reopen_regressed_item(self.agenda.agenda_id, item_id,
                    reason_ref=MANUAL_HOLD, evidence_ref=self.historical_achievements[item_id]["resolution_ref"])
                self.regressed_items.add(item_id)
            if self.restored_items or self.manual_confirmation_items or self._single_retries:
                self.history_status, self.history_reason = "RESTORED", "B2_HISTORICAL_COMPLETION_RESTORED"
            elif any(a.asset_kind == "task.completion_history" and
                    dict(a.stable_identity.identity).get("plan_id") == self.definition["plan_id"] for a in index.assets):
                self.history_reason = "B2_HISTORY_PLAN_VERSION_CHANGED_NEW_PROGRESS"
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._history_error = "B2_HISTORY_UNAVAILABLE:" + str(exc)
            self.history_status, self.history_reason = "UNAVAILABLE", self._history_error
            self.details["history"] = {"reason": self._history_error}

    def _history_for_update(self):
        index = self.plan_service.index.load().index
        if self.plan_service.load("task.plan." + self.definition["plan_id"]).payload["content_hash"] != self.definition["content_hash"]:
            raise TaskPlanError("B2_PLAN_SELECTION_OR_REVISION_CHANGED_RELOAD_REQUIRED")
        data = self._read_history(index)
        if data["revision"] != self._history_revision: raise TaskPlanError("B2_HISTORY_REVISION_CONFLICT_RELOAD_REQUIRED")
        return index, data

    def _report_reconciliation(self, outcomes):
        # Display facts only. Never restore a session, retry allowance or an EC3 completion from them.
        if all(self._reported_outcomes.get(key) == value for key, value in outcomes.items()):
            return
        index, data = self._history_for_update()
        data["reconciliation"] = {**self._reported_outcomes, **outcomes}
        self._publish_history(index, data)

    def _persist_completion(self, record):
        self._validate_completion_record(record)
        index, data = self._history_for_update()
        existing = next((r for r in data["records"] if r["item_id"] == record["item_id"]), None)
        if existing is not None:
            if existing["resolution_ref"] != record["resolution_ref"]:
                raise TaskPlanError("B2_ITEM_ALREADY_HISTORICALLY_COMPLETED")
            return existing
        data["records"].append(record)
        data.get("unresolved_side_effects", {}).pop(record["item_id"], None)
        data.get("single_retries", {}).pop(record["item_id"], None)
        data.get("reconciliation", {}).pop(record["item_id"], None)
        if record["evidence"].get("reconciliation_outcome") == FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED:
            data.setdefault("reconciliation", {})[record["item_id"]] = FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED
        self._publish_history(index, data)
        self.history_status, self.history_reason = "SAVED", "B2_COMPLETION_EVIDENCE_DURABLY_COMMITTED"
        return record

    def _publish_history(self, index, data):
        data["revision"] += 1
        relative = Path("task_plans") / self.definition["plan_id"] / "completion_history" / self.definition["content_hash"][7:] / f"r{data['revision']}-{uuid4().hex}.json"
        target = self.plan_service.manifest.project_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = (_json(data) + "\n").encode("utf-8")
        # As in B1, an immutable file is published only by the existing index CAS.
        with target.open("xb") as handle:
            handle.write(raw); handle.flush(); os.fsync(handle.fileno())
        entry = KoyoriProjectAssetEntry(asset_id=self._history_asset_id(), asset_kind="task.completion_history", ownership="internal",
            stable_identity=KoyoriProjectStableIdentity("task.completion_history", self._history_identity()),
            locator=KoyoriProjectAssetLocator("internal", relative_path=relative.as_posix()),
            fingerprint={"sha256": "sha256:" + sha256(raw).hexdigest()}, authority=HISTORY_SCHEMA,
            display_name=self.definition["goal"]["title"] + " · 历史完成证据")
        self.plan_service.index.compare_and_swap_write(replace(index, index_revision=index.index_revision + 1,
            assets=tuple(a for a in index.assets if a.asset_id != entry.asset_id) + (entry,)), expected_revision=index.index_revision)
        self._history_revision, self._history_records = data["revision"], data["records"]
        self._reported_outcomes = data.get("reconciliation", {})

    def _current(self):
        if self._history_error: raise TaskPlanError(self._history_error)
        if self.session.status in {"CANCELLED", "EXHAUSTED"}:
            raise TaskPlanError("B2_SESSION_" + self.session.status)
        try:
            selected = self.plan_supplier()
        except (OSError, ValueError):
            self.kernel.cancel(self.session.session_id)
            raise
        if selected is None or selected.payload["content_hash"] != self.definition["content_hash"]:
            self.kernel.cancel(self.session.session_id)
            raise TaskPlanError("B2_PLAN_SELECTION_OR_REVISION_CHANGED_RELOAD_REQUIRED")
        # Use the existing BE4 budget, not an additional timer or scheduler.
        self.kernel._check_budget(self.session, int(time.time() * 1000))

    def _item(self, item_id):
        self._current()
        item = next((i for i in self.definition["items"] if i["item_id"] == item_id), None)
        if item is None or item["kind"] != "SUBTASK": raise TaskPlanError("B2_SUBTASK_REQUIRED")
        return item

    def _begin(self, item_id, reason):
        item = self._item(item_id)
        if item_id in self.manual_confirmation_items:
            raise TaskPlanError(MANUAL_HOLD)
        if self.active_item and self.active_item != item_id: raise TaskPlanError("B2_SINGLE_ACTIVE_SUBTASK_REQUIRED")
        state = self.agenda.items[item_id].state
        if state == "WAITING":
            self.ec3.clear_wait(self.agenda.agenda_id, item_id,
                wait_ref=self.agenda.items[item_id].wait_ref, resolution_ref="b2.explicit-recheck." + uuid4().hex)
        if self.agenda.items[item_id].state == "READY": self.ec3.start_item(self.agenda.agenda_id, item_id)
        elif self.agenda.items[item_id].state != "IN_PROGRESS": raise TaskPlanError("B2_SUBTASK_NOT_READY")
        self.active_item = item_id
        self.ec3.mark_waiting(self.agenda.agenda_id, item_id, wait_ref="b2.evidence." + uuid4().hex, reason=reason)
        self.details[item_id] = {"reason": reason}
        return item

    def _release_active_wait(self, item_id, *, resolution_prefix="b2.session-stopped"):
        if item_id in self.agenda.items and self.agenda.items[item_id].wait_ref:
            self.ec3.clear_wait(
                self.agenda.agenda_id,
                item_id,
                wait_ref=self.agenda.items[item_id].wait_ref,
                resolution_ref=f"{resolution_prefix}.{uuid4().hex}",
            )
        if self.active_item == item_id:
            self.active_item = ""
        self.ec3.refresh(self.agenda.agenda_id)

    def _complete(self, item_id, evidence):
        self._current()
        evidence = {**evidence, "project_id": self.definition["project_id"], "plan_hash": self.definition["content_hash"],
                    "item_id": item_id, "session_id": self.session.session_id}
        ref = _resolution_ref(evidence)
        record = {"item_id": item_id, "completed_at_ms": int(time.time() * 1000),
            "evidence": evidence, "resolution_ref": ref}
        if item_id in self.regressed_items and item_id in self.historical_achievements:
            # Preserve the original immutable historical archive in Project Asset Index;
            # validate the fresh repair evidence and restore live EC3 completion for this session.
            self._validate_completion_record(record)
            if item_id in self.manual_confirmation_items or item_id in self._single_retries:
                index, data = self._history_for_update()
                data.get("unresolved_side_effects", {}).pop(item_id, None)
                data.get("single_retries", {}).pop(item_id, None)
                data["reconciliation"][item_id] = FACT_HISTORICAL_VERIFIED_RETAINED
                data["records"] = [record if r["item_id"] == item_id else r for r in data["records"]]
                self._publish_history(index, data)
            else:
                self._report_reconciliation({item_id: FACT_HISTORICAL_VERIFIED_RETAINED})
            if self.agenda.items[item_id].state != "COMPLETED":
                if self.agenda.items[item_id].wait_ref:
                    self.ec3.clear_wait(self.agenda.agenda_id, item_id, wait_ref=self.agenda.items[item_id].wait_ref, resolution_ref=ref)
                if self.agenda.items[item_id].state == "READY":
                    self.ec3.start_item(self.agenda.agenda_id, item_id)
                self.ec3.complete_item(self.agenda.agenda_id, item_id, resolution_ref=ref,
                    historical_completed_at_ms=record["completed_at_ms"])
            self.regressed_items.discard(item_id)
            self._single_retries.pop(item_id, None)
            self.manual_confirmation_items.pop(item_id, None)
            self.details[item_id] = {
                "reason": "B2_REGRESSED_ITEM_REPAIRED_AND_VERIFIED",
                **record,
                "repaired_in_session": True,
                "fact_class": FACT_HISTORICAL_VERIFIED_RETAINED,
                "historical_record": deepcopy(self.historical_achievements[item_id]),
                "current_condition_satisfied": True,
                "execution_authorized": False,
            }
            self.active_item = ""
            return
        record = self._persist_completion(record)
        self._single_retries.pop(item_id, None)
        self.historical_achievements[item_id] = deepcopy(record)
        self.manual_confirmation_items.pop(item_id, None)
        self.details[item_id] = {"reason": "B2_HISTORY_COMMITTED_PROJECTION_PENDING", **record,
            "current_condition_satisfied": None, "execution_authorized": False}
        if self.agenda.items[item_id].state != "COMPLETED":
            if self.agenda.items[item_id].wait_ref:
                self.ec3.clear_wait(self.agenda.agenda_id, item_id, wait_ref=self.agenda.items[item_id].wait_ref, resolution_ref=ref)
            if self.agenda.items[item_id].state == "READY":
                self.ec3.start_item(self.agenda.agenda_id, item_id)
            self.ec3.complete_item(self.agenda.agenda_id, item_id, resolution_ref=ref,
                historical_completed_at_ms=record["completed_at_ms"])
        self.details[item_id]["reason"] = "B2_COMPLETION_EVIDENCE_ACCEPTED"
        self.active_item = ""

    @staticmethod
    def _fresh(scene, *, now_ms=None):
        validity = project_scene_state_age_validity(scene, now_ms=time.monotonic() * 1000 if now_ms is None else now_ms)
        if not validity.is_current or scene.get("fresh") is not True:
            raise TaskPlanError("B2_SCENE_NOT_CURRENT")
        return validity.to_dict()

    @classmethod
    def _predicate(cls, scene, declaration, *, verified_timing=None):
        if verified_timing is None:
            cls._fresh(scene)
        elif verified_timing.get("is_current") is not True:
            raise TaskPlanError("B2_CAUSAL_AFTER_WAS_NOT_CURRENT")
        predicate = normalize_scene_state_predicate(declaration)
        if predicate.scope != "scene": raise TaskPlanError("B2_BOUND_TARGET_PREDICATE_REQUIRES_TARGET_EVIDENCE")
        if not scene_state_satisfies_predicate(scene, predicate): raise TaskPlanError("B2_SCENE_PREDICATE_NOT_SATISFIED")

    def observe(self, item_id):
        with self.kernel.transition_lock:
            item = self._item(item_id)
            kind = item["completion"]["kind"]
            if kind not in {"OBSERVATION_ONLY", "SCENE_PREDICATE"}: raise TaskPlanError("B2_OBSERVATION_CANNOT_COMPLETE_THIS_KIND")
            if self.agenda.items[item_id].state == "COMPLETED": return
            if self.observation_supplier is None: raise TaskPlanError("B2_OBSERVATION_OWNER_UNAVAILABLE")
            if self.observing: raise TaskPlanError("B2_OBSERVATION_ALREADY_PENDING")
            self._begin(item_id, "B2_WAITING_FORMAL_OBSERVATION")
            self.observing = True
        try:
            packet = self.observation_supplier()  # original Resident Fresh Observe, never caller-supplied facts
            with self.kernel.transition_lock:
                self._current()
                if packet.get("ok") is not True: raise TaskPlanError("B2_OBSERVATION_FAILED:" + str(packet.get("reason", "")))
                scene = packet.get("scene_state", {})
                timing = self._fresh(scene)
                if kind == "SCENE_PREDICATE": self._predicate(scene, item["completion"]["predicate"])
                self._complete(item_id, {"kind": kind, "source": "Resident.observe_fresh_once",
                    "scene_state": deepcopy(scene),
                    "frame_id": scene.get("frame_id"), "timing": timing,
                    "source_identity": scene.get("perception", {}).get("frame_manifest", {}),
                    "observation_session_id": packet.get("observation_session_id", "")})
        except (OSError, ValueError, RuntimeError) as exc:
            self.details[item_id] = {"reason": str(exc)}
            raise
        finally:
            self.observing = False

    def manual_review(self, item_id, *, approved, note):
        with self.kernel.transition_lock:
            item = self._item(item_id)
            if item["completion"]["kind"] != "MANUAL_REVIEW": raise TaskPlanError("B2_MANUAL_REVIEW_CANNOT_REPLACE_FORMAL_EVIDENCE")
            if self.agenda.items[item_id].state == "COMPLETED": return
            if approved is not True: return
            if not str(note).strip(): raise TaskPlanError("B2_MANUAL_REVIEW_NOTE_REQUIRED")
            self._begin(item_id, "B2_EXPLICIT_USER_REVIEW")
            self._complete(item_id, {"kind": "MANUAL_REVIEW", "actor": "USER", "note": str(note),
                "review_id": "manual.review." + uuid4().hex, "plan_hash": self.definition["content_hash"], "item_id": item_id})

    def arm_run(self, item_id):
        with self.kernel.transition_lock:
            item = self._item(item_id)
            if item_id in self._single_retries:
                raise TaskPlanError("B2_SINGLE_RETRY_REQUIRES_AP1_HANDOFF")
            if item["completion"]["kind"] not in {"ACTION_VERIFIED", "ACTION_THEN_SCENE"}: raise TaskPlanError("B2_ACTION_CONDITION_REQUIRED")
            if self.agenda.items[item_id].state == "COMPLETED": raise TaskPlanError("B2_ITEM_ALREADY_HISTORICALLY_COMPLETED")
            if item.get("skill_binding"): raise TaskPlanError("B2_EXACT_SKILL_BINDING_REQUIRES_AP1_HANDOFF")
            if self.pending_run is not None: raise TaskPlanError("B2_CANONICAL_RUN_ALREADY_BOUND")
            self._begin(item_id, "B2_WAITING_USER_STARTED_CANONICAL_RUN")
            self.armed_item = item_id

    def bind_run(self, ticket):
        if not self.armed_item: return
        from automation_studio.canonical_application_run_service import CanonicalApplicationRunTicket
        with self.kernel.transition_lock:
            self._current()
            if not isinstance(ticket, CanonicalApplicationRunTicket): raise TaskPlanError("B2_FORMAL_RESERVATION_REQUIRED")
            self.pending_run = (self.armed_item, ticket)
            self.armed_item = ""
            self.details[self.active_item] = {"reason": "B2_WAITING_CANONICAL_TERMINAL", "run_id": ticket.run_id}

    def accept_outcome(self, outcome, *, postcondition_verification=None):
        if self.pending_run is None: return
        from automation_studio.canonical_application_run_service import CanonicalApplicationRunOutcome
        item_id, ticket = self.pending_run
        with self.kernel.transition_lock:
            self._current()
            if not isinstance(outcome, CanonicalApplicationRunOutcome) or outcome.run_id != ticket.run_id or outcome.request != ticket.request:
                raise TaskPlanError("B2_CANONICAL_RUN_IDENTITY_MISMATCH")
            if self.application_service is None: raise TaskPlanError("B2_CANONICAL_EVIDENCE_OWNER_REQUIRED")
            receipt = self.application_service.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
            revalidated_post = None
            if postcondition_verification is not None:
                if (not isinstance(postcondition_verification, dict)
                        or not isinstance(postcondition_verification.get("causal_verification"), dict)
                        or not isinstance(postcondition_verification.get("verification_contract"), dict)):
                    self.details[item_id] = {
                        "reason": "B2_POSTCONDITION_VERIFICATION_INCOMPLETE",
                        "run_id": outcome.run_id,
                        "effect_classification": "UNKNOWN",
                    }
                    self.pending_run = None
                    return
                revalidate_post = getattr(self.application_service, "revalidate_postcondition_evidence", None)
                if not callable(revalidate_post):
                    raise TaskPlanError("B2_POSTCONDITION_OWNER_REQUIRED")
                revalidated_post = revalidate_post(outcome.run_id, expected_verification=postcondition_verification)
            truth = terminal_receipt_truth(receipt, postcondition_verification=revalidated_post)
            effect_class = canonical_effect_classification(receipt, postcondition_verification=revalidated_post)
            self.details[item_id] = {
                "reason": "B2_CANONICAL_EFFECT_" + truth["effect_state"],
                "run_id": outcome.run_id,
                "truth": truth,
                "effect_classification": effect_class,
            }
            if not (truth["canonical_terminal"] and truth["execution_succeeded"] and truth["body_clean"] and truth["effect_state"] == "VERIFIED"):
                self.pending_run = None
                return
            item = self._item(item_id)
            after_scene = None
            causal_ref = ""
            if revalidated_post is not None:
                proof = revalidated_post.get("causal_verification", {})
                causal_ref = str(proof.get("evidence_ref", ""))
                if item["completion"]["kind"] == "ACTION_THEN_SCENE":
                    if not _predicate_matches_contract(item["completion"]["predicate"], revalidated_post.get("verification_contract")):
                        self.details[item_id]["reason"] = "B2_POSTCONDITION_CONTRACT_MISMATCH"
                        raise TaskPlanError("B2_POSTCONDITION_CONTRACT_MISMATCH")
                    after_scene = deepcopy(revalidated_post.get("scene_state", {}))
                    if proof.get("after_scene_hash") != _evidence_hash(after_scene):
                        raise TaskPlanError("B2_CAUSAL_AFTER_SCENE_MISMATCH")
                    try:
                        self._predicate(after_scene, item["completion"]["predicate"], verified_timing=proof.get("after_timing", {}))
                    except (ValueError, RuntimeError) as exc:
                        self.details[item_id] = {"reason": str(exc), "run_id": outcome.run_id, "truth": truth, "effect_classification": effect_class}
                        raise
            elif item["completion"]["kind"] == "ACTION_THEN_SCENE":
                found = False
                for dispatch in outcome.result.goal_dispatch_results.values():
                    r = dispatch.get("dispatch_receipt") or {}
                    semantic = r.get("payload", {}).get("semantic_action_result", {})
                    proof = semantic.get("causal_verification", {})
                    if (proof == receipt.get("semantic_verification", {}).get("causal_verification")
                        and causal_verdict_matches(proof, run_id=outcome.run_id, action_id=r.get("dispatch_id", ""))
                        and proof.get("outcome") == "CONFIRMED"
                        and proof.get("after_scene_hash") == _evidence_hash(semantic.get("after_scene", {}))):
                        try:
                            # The exact terminal proof attests freshness at verification.
                            # UI delivery delay cannot invalidate historical completion,
                            # nor turn that historical frame into a current observation.
                            self._predicate(semantic.get("after_scene", {}), item["completion"]["predicate"],
                                verified_timing=proof.get("after_timing", {}))
                        except (ValueError, RuntimeError) as exc:
                            self.details[item_id] = {"reason": str(exc), "run_id": outcome.run_id, "truth": truth, "effect_classification": effect_class}
                            raise
                        found = True
                        after_scene = deepcopy(semantic["after_scene"])
                        causal_ref = str(proof.get("evidence_ref", ""))
                        break
                if not found: raise TaskPlanError("B2_CAUSAL_AFTER_SCENE_REQUIRED")
            else:
                causal_ref = str(receipt.get("semantic_verification", {}).get("causal_verification", {}).get("evidence_ref", ""))
            self._complete(item_id, {"kind": item["completion"]["kind"], "run_id": outcome.run_id,
                "canonical_receipt": receipt, "receipt_hash": _hash(receipt),
                **({"postcondition_verification": revalidated_post,
                    "postcondition_verification_hash": _hash(revalidated_post)} if revalidated_post is not None else {}),
                **({"after_scene": after_scene} if after_scene is not None else {}),
                "source_sha256": receipt["source_blueprint_sha256"], "truth": truth,
                "effect_classification": effect_class,
                "execution_settings": receipt.get("execution_settings", {}),
                "causal_evidence_ref": causal_ref})
            self.pending_run = None

    def next_ready_subtask(self):
        """Deterministically pick the next READY subtask from EC3 without user prompting."""
        with self.kernel.transition_lock:
            self._current()
            if self.manual_confirmation_items:
                raise TaskPlanError(MANUAL_HOLD)
            self.ec3.refresh(self.agenda.agenda_id)
            for item in self.definition["items"]:
                if item["kind"] != "SUBTASK":
                    continue
                if self.agenda.items[item["item_id"]].state == "READY":
                    return deepcopy(item)
            return None

    def verify_skill_binding(self, item, *, allowed_capability_ids=()):
        """Reprove exact skill_binding (capability_id, revision, content_hash, bytes, closure) against Registry."""
        registry = self.registry_repository
        if registry is None:
            raise TaskPlanError("B2_SKILL_BINDING_REGISTRY_REQUIRED")
        from automation_studio.learned_capability_manifest import load_learned_capability_manifest
        from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
        try:
            state = registry.synchronize(persist=True)
        except Exception as exc:
            raise TaskPlanError(f"B2_SKILL_BINDING_REGISTRY_SYNC_FAILED:{exc}") from exc
        entries_raw = list(state.get("entries", []) or [])
        by_key = {str(raw.get("entry_key", "")): raw for raw in entries_raw if isinstance(raw, dict)}
        reg_rev = str(state.get("registry_revision", ""))
        lib_res = registry.library_repository.load()
        if not lib_res.ok:
            raise TaskPlanError(f"B2_SKILL_BINDING_LIBRARY_BLOCKED:{lib_res.error_code}")
        lib_by_key = {
            f"{str(raw.get('capability_id', '')).strip()}@{str(raw.get('learned_capability_revision', '')).strip()}": raw
            for raw in list((lib_res.state or {}).get("entries", []) or [])
            if isinstance(raw, dict) and bool(raw.get("enabled", True))
        }
        allowed_set = tuple(dict.fromkeys(str(c).strip() for c in allowed_capability_ids if str(c).strip()))
        # Re-verify permitted alternative/prerequisite capabilities present in Registry.
        for alt_id in allowed_set:
            matching_alts = [
                raw for raw in entries_raw
                if raw.get("capability_id") == alt_id and raw.get("admission_state") == "approved" and raw.get("enabled", True)
            ]
            for raw_alt in matching_alts:
                alt_entry = LearnedCapabilityRegistryEntry.from_dict(raw_alt)
                try:
                    alt_bp = registry.resolve_exact_entry(
                        alt_entry, expected_registry_revision=reg_rev, expected_root=registry.root, persist=False,
                    )
                    lib_alt = lib_by_key.get(alt_entry.entry_key)
                    if lib_alt is not None:
                        registry.load_verified_dependency_closure(lib_alt, alt_bp)
                except Exception as exc:
                    raise TaskPlanError(f"B2_ALLOWED_CAPABILITY_INTEGRITY_FAILED:{alt_entry.entry_key}:{exc}") from exc
        binding = item.get("skill_binding")
        if not binding:
            return None
        cid = str(binding["capability_id"]).strip()
        rev = str(binding["revision"]).strip()
        entry_key = f"{cid}@{rev}"
        if allowed_set and cid not in allowed_set:
            raise TaskPlanError(f"B2_SKILL_BINDING_NOT_PERMITTED:{entry_key}")
        raw = by_key.get(entry_key)
        if raw is None:
            if any(str(e.get("capability_id", "")) == cid for e in entries_raw):
                raise TaskPlanError(f"B2_SKILL_BINDING_REVISION_MISMATCH:{entry_key}")
            raise TaskPlanError(f"B2_SKILL_BINDING_MISSING:{entry_key}")
        if raw.get("admission_state") != "approved" or not bool(raw.get("enabled", True)):
            raise TaskPlanError(f"B2_SKILL_BINDING_NOT_APPROVED:{entry_key}")
        entry = LearnedCapabilityRegistryEntry.from_dict(raw)
        try:
            blueprint_path = registry.resolve_exact_entry(
                entry, expected_registry_revision=reg_rev, expected_root=registry.root, persist=False,
            )
            lib_raw = lib_by_key.get(entry_key)
            if lib_raw is None:
                raise TaskPlanError(f"B2_SKILL_BINDING_LIBRARY_MEMBERSHIP_MISSING:{entry_key}")
            registry.load_verified_dependency_closure(lib_raw, blueprint_path)
            manifest = load_learned_capability_manifest(registry.root / entry.manifest_relative_path)
        except TaskPlanError:
            raise
        except Exception as exc:
            raise TaskPlanError(f"B2_SKILL_BINDING_INTEGRITY_FAILED:{entry_key}:{exc}") from exc
        if (manifest.capability_id != cid or manifest.revision != rev
                or manifest.content_hash != entry.content_hash):
            raise TaskPlanError(f"B2_SKILL_BINDING_MANIFEST_MISMATCH:{entry_key}")
        return {
            "capability_id": cid,
            "revision": rev,
            "entry_key": entry_key,
            "content_hash": entry.content_hash,
            "registry_revision": reg_rev,
            "blueprint_sha256": entry.blueprint_sha256,
            "goal_intent": manifest.intent_family,
            "composition_family": str((manifest.applicability or {}).get("composition_family") or "verified_atomic_side_effect"),
            "side_effect_policy": manifest.side_effect_policy,
            "effect_signature": deepcopy(dict(manifest.effect_signature or {})),
        }

    def _infer_goal_context_from_registry(self, item, *, allowed_capability_ids, goal_intent, composition_family, side_effect_policy):
        intent = str(goal_intent or "").strip()
        family = str(composition_family or "").strip()
        policy = str(side_effect_policy or "").strip()
        if intent and family and policy:
            return intent, family, policy
        if self.registry_repository is None:
            return intent, family or "verified_atomic_side_effect", policy or "SEND_INPUT"
        state = self.registry_repository.synchronize(persist=False)
        pred = item["completion"].get("predicate") or {}
        target_path = str(pred.get("scene_path", "")).strip()
        allowed = set(allowed_capability_ids or ())
        candidates = [
            raw for raw in list(state.get("entries", []) or [])
            if raw.get("admission_state") == "approved"
            and raw.get("enabled", True)
            and (not allowed or raw.get("capability_id") in allowed)
            and (not target_path or str((raw.get("effect_signature") or {}).get("scene_path", "")).strip() == target_path)
        ]
        if candidates:
            chosen = candidates[0]
            intent = intent or str(chosen.get("intent_family") or "")
            family = family or str((chosen.get("applicability") or {}).get("composition_family") or "verified_atomic_side_effect")
            policy = policy or str(chosen.get("side_effect_policy") or "SEND_INPUT")
        return intent, family or "verified_atomic_side_effect", policy or "SEND_INPUT"

    def _acquire_fresh_scene(self, *, host=None):
        """Read ONE fresh formal SceneState from the original Resident observation owner."""
        if callable(self.observation_supplier):
            packet = self.observation_supplier()
        else:
            host_ref = host or self.host or getattr(self.practice_session_service, "_host", None)
            env_ctx = getattr(host_ref, "_environment_context", None) if host_ref is not None else None
            observe_fresh = getattr(env_ctx, "observe_fresh_once", None)
            if callable(observe_fresh):
                sample = observe_fresh()
                if isinstance(sample, dict):
                    packet = sample
                else:
                    ok = bool(getattr(sample, "ok", getattr(sample, "fresh", True)))
                    scene_obj = getattr(sample, "scene_state", None)
                    packet = {
                        "ok": bool(ok and isinstance(scene_obj, dict)),
                        "reason": str(getattr(sample, "reason", "") or ""),
                        "scene_state": deepcopy(scene_obj) if isinstance(scene_obj, dict) else {},
                        "observation_session_id": str(getattr(sample, "observation_session_id", "") or ""),
                    }
            elif callable(getattr(host_ref, "observe_environment_once", None)):
                packet = host_ref.observe_environment_once()
            else:
                raise TaskPlanError("B2_OBSERVATION_OWNER_UNAVAILABLE")
        if not isinstance(packet, dict) or packet.get("ok") is not True:
            reason = str((packet or {}).get("reason", "")) if isinstance(packet, dict) else "INVALID_PACKET"
            raise TaskPlanError("B2_OBSERVATION_FAILED:" + reason)
        scene = packet.get("scene_state", {})
        if not isinstance(scene, dict):
            raise TaskPlanError("B2_OBSERVATION_SCENE_INVALID")
        timing = self._fresh(scene)
        return packet, scene, timing

    def _observe_item_if_satisfied(self, item_id, *, host=None):
        """Verify whether a SCENE_PREDICATE subtask already holds in the live world (zero actions)."""
        with self.kernel.transition_lock:
            item = self._item(item_id)
            if item["completion"]["kind"] != "SCENE_PREDICATE":
                return False
            if self.agenda.items[item_id].state == "COMPLETED":
                return True
        packet, scene, timing = self._acquire_fresh_scene(host=host)
        predicate = normalize_scene_state_predicate(item["completion"]["predicate"])
        if predicate.scope != "scene":
            raise TaskPlanError("B2_BOUND_TARGET_PREDICATE_REQUIRES_TARGET_EVIDENCE")
        found, _ = read_scene_path(scene, predicate.scene_path)
        if not found:
            raise TaskPlanError(f"B2_SCENE_PREDICATE_FACT_MISSING:{predicate.scene_path}")
        if not scene_state_satisfies_predicate(scene, predicate):
            return False
        with self.kernel.transition_lock:
            self._current()
            self._begin(item_id, "B2_WAITING_FORMAL_OBSERVATION")
            self._complete(item_id, {
                "kind": "SCENE_PREDICATE",
                "source": "Resident.observe_fresh_once",
                "scene_state": deepcopy(scene),
                "frame_id": scene.get("frame_id"),
                "timing": timing,
                "source_identity": scene.get("perception", {}).get("frame_manifest", {}),
                "observation_session_id": packet.get("observation_session_id", ""),
            })
            self.details[item_id]["fact_class"] = FACT_HISTORICAL_VERIFIED_RETAINED
            self.details[item_id]["current_condition_satisfied"] = True
        return True

    def reconcile_world_state(self, *, host=None):
        """Re-check live SceneState against COMPLETED subtasks; retain intact facts, reopen only regressed items."""
        _, scene, timing = self._acquire_fresh_scene(host=host)
        retained_items = []
        regressed_items = []
        checked_items = []
        with self.kernel.transition_lock:
            self._current()
            self.ec3.refresh(self.agenda.agenda_id)
            for item_id, source in tuple(self.manual_confirmation_items.items()):
                item = self._item(item_id)
                if (item["completion"]["kind"] in {"ACTION_THEN_SCENE", "SCENE_PREDICATE"}
                        and terminal_receipt_truth(source["canonical_receipt"])["body_clean"]):
                    self._settle_observation(item, source, scene, timing, hold=None)
            if self.manual_confirmation_items:
                raise TaskPlanError(MANUAL_HOLD)
            for item in self.definition["items"]:
                if item["kind"] != "SUBTASK":
                    continue
                item_id = item["item_id"]
                if self.agenda.items[item_id].state != "COMPLETED":
                    continue
                # A later change to a status lamp cannot undo a confirmed one-off delivery.
                evidence = self.details[item_id].get("evidence") or {}
                if evidence.get("decision") == "MARK_APPLIED" or (
                        evidence.get("reconciliation_outcome") == FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED
                        and _item_reconciliation_policy(item)["reversibility"] == "AT_MOST_ONCE"):
                    continue
                kind = item["completion"]["kind"]
                if kind not in {"SCENE_PREDICATE", "ACTION_THEN_SCENE"}:
                    continue
                predicate = normalize_scene_state_predicate(item["completion"]["predicate"])
                if predicate.scope != "scene":
                    continue
                checked_items.append(item_id)
                found, actual = read_scene_path(scene, predicate.scene_path)
                if not found:
                    raise TaskPlanError(f"B2_RECONCILE_FACT_MISSING:{item_id}:{predicate.scene_path}")
                if scene_state_satisfies_predicate(scene, predicate):
                    retained_items.append(item_id)
                    detail = self.details.setdefault(item_id, {})
                    detail["fact_class"] = FACT_HISTORICAL_VERIFIED_RETAINED
                    detail["current_condition_satisfied"] = True
                    detail["reconciled_frame_id"] = scene.get("frame_id")
                else:
                    if item_id not in self.historical_achievements:
                        hist = next((r for r in self._history_records if r["item_id"] == item_id), None)
                        if hist is not None:
                            self.historical_achievements[item_id] = deepcopy(hist)
                    frame_ref = str(scene.get("frame_id") or f"obs.{timing.get('observed_at_ms', 0)}")
                    self.ec3.reopen_regressed_item(
                        self.agenda.agenda_id,
                        item_id,
                        reason_ref="B2_WORLD_STATE_REGRESSED",
                        evidence_ref=f"frame:{frame_ref}",
                    )
                    self.regressed_items.add(item_id)
                    regressed_items.append(item_id)
                    hist_at = (self.historical_achievements.get(item_id) or {}).get("completed_at_ms", 0)
                    self.details[item_id] = {
                        "reason": "B2_WORLD_STATE_REGRESSED",
                        "fact_class": FACT_WORLD_STATE_REGRESSED,
                        "regressed": True,
                        "current_condition_satisfied": False,
                        "regressed_frame_id": scene.get("frame_id"),
                        "observed_value": actual,
                        "historical_completed_at_ms": hist_at,
                    }
            self.ec3.refresh(self.agenda.agenda_id)
            summary = {
                "kind": "world_reconciliation",
                "checked_items": checked_items,
                "retained_items": retained_items,
                "regressed_items": regressed_items,
                "frame_id": scene.get("frame_id"),
                "observed_at_ms": timing.get("observed_at_ms"),
            }
            self.reconciliation_log.append(summary)
            self._report_reconciliation({**dict.fromkeys(retained_items, FACT_HISTORICAL_VERIFIED_RETAINED),
                                         **dict.fromkeys(regressed_items, FACT_WORLD_STATE_REGRESSED)})
            return summary

    def _save_single_retry(self, source, *, actor, decision, note):
        item_id = source["item_id"]
        index, data = self._history_for_update()
        data.get("unresolved_side_effects", {}).pop(item_id, None)
        data.setdefault("single_retries", {})[item_id] = {
            "source": source, "actor": actor, "decision": decision, "note": note,
            "decided_at_ms": int(time.time() * 1000)}
        data.setdefault("reconciliation", {})[item_id] = FACT_UNCERTAIN_ACTION_RETRY_ALLOWED
        self._publish_history(index, data)
        self._single_retries = data["single_retries"]
        self.manual_confirmation_items.pop(item_id, None)
        self.details[item_id] = {"reason": decision, "run_id": source["run_id"], "effect_classification": "UNKNOWN"}

    def _claim_single_retry(self, item_id):
        # Consume the decision before issuing input. An interrupted retry must not
        # replay a second time from an earlier approval after a restart.
        index, data = self._history_for_update()
        source = data["single_retries"].pop(item_id)["source"]
        data.setdefault("unresolved_side_effects", {})[item_id] = source
        data["reconciliation"][item_id] = FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM
        self._publish_history(index, data)
        self._single_retries.pop(item_id)
        self.manual_confirmation_items[item_id] = source
        self._reconcile_retries[item_id] = source["retry_count"]

    def resolve_manual_confirmation(self, item_id, *, decision, note, actor="USER", expected_history_revision=None):
        with self.kernel.transition_lock:
            item = self._item(item_id)
            if expected_history_revision is not None and expected_history_revision != self._history_revision:
                raise TaskPlanError("B2_HISTORY_REVISION_CONFLICT_RELOAD_REQUIRED")
            if (actor != "USER" or decision not in ("MARK_APPLIED", "ALLOW_SINGLE_RETRY")
                    or not isinstance(note, str) or not note.strip() or len(note) > 1000):
                raise TaskPlanError("B2_EXPLICIT_USER_DECISION_AND_NOTE_REQUIRED")
            source = self.manual_confirmation_items.get(item_id)
            if not source:
                raise TaskPlanError("B2_UNRESOLVED_ACTION_REQUIRED")
            truth = terminal_receipt_truth(source["canonical_receipt"])
            if not truth["body_clean"]:
                raise TaskPlanError("B2_TERMINAL_RELEASE_UNCONFIRMED")
            if decision == "ALLOW_SINGLE_RETRY":
                self._save_single_retry(source, actor=actor, decision=decision, note=note.strip())
            else:
                self._complete(item_id, {"kind": item["completion"]["kind"], "actor": actor,
                    "decision": decision, "note": note.strip(), "uncertain_action": source,
                    "run_id": source["run_id"], "receipt_hash": source["receipt_hash"], "truth": truth,
                    "verified_learning_eligible": False, "effect_classification": "UNKNOWN"})

    def reconcile_uncertain_action(self, item_id, *, session_snapshot, episode, host=None):
        """Reconcile an executed run whose post-observation was uncertain/interrupted before deciding next action.

        Never blindly retries a started run (retry_safe=False):
        1. Fresh post-action observation proves goal achieved -> RECONCILED_ALREADY_APPLIED (0 duplicate actions).
        2. Fresh post-action observation proves unapplied + not in_progress + explicit safe retry policy & budget
           -> RECONCILED_NOT_APPLIED_RETRY_ALLOWED.
        3. Observation unavailable/stale/missing/in_progress or AT_MOST_ONCE / budget exhausted
           -> MANUAL_CONFIRM_REQUIRED_UNKNOWN_SIDE_EFFECT (honest stop, ask human).
        """
        with self.kernel.transition_lock:
            item = self._item(item_id)
            policy = _item_reconciliation_policy(item)
            retries_used = int(self._reconcile_retries.get(item_id, 0))
        session_id = str((session_snapshot or {}).get("session_id", "")).strip()
        episode_id = str((episode or {}).get("episode_id", "")).strip()
        episode_hash = str((episode or {}).get("content_hash", "")).strip()
        run = (episode or {}).get("canonical_run") if isinstance((episode or {}).get("canonical_run"), dict) else {}
        run_id = str(run.get("run_id", "")).strip()
        raw_receipt = run.get("terminal_receipt") if isinstance(run.get("terminal_receipt"), dict) else {}
        source = None

        def _hold(reason_code, *, truth_obj=None, frame_id=None, effect_class="UNKNOWN"):
            rec = {
                "kind": "uncertain_action_reconciliation",
                "item_id": item_id,
                "outcome": FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM,
                "confirmed_applied": False,
                "retry_allowed": False,
                "manual_confirmation_required": True,
                "reason": reason_code,
                "run_id": run_id,
                "practice_session_id": session_id,
                "practice_episode_id": episode_id,
                "frame_id": frame_id,
                "reversibility": policy["reversibility"],
            }
            with self.kernel.transition_lock:
                self.details[item_id] = {
                    "reason": reason_code,
                    "fact_class": FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM,
                    "reconciliation_outcome": FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM,
                    "manual_confirmation_required": True,
                    "run_id": run_id,
                    "practice_session_id": session_id,
                    "practice_episode_id": episode_id,
                    "effect_classification": effect_class,
                    "reversibility": policy["reversibility"],
                    **({"truth": truth_obj, "body_clean": bool(truth_obj.get("body_clean", False))}
                       if isinstance(truth_obj, dict) else {}),
                }
                self.reconciliation_log.append(rec)
                if source is None:
                    # A diagnostic without a revalidated run cannot be made into a
                    # resolvable side effect or a user-confirmed completion.
                    self._report_reconciliation({item_id: rec["outcome"]})
                else:
                    pending = {**source, "reason": reason_code}
                    self._validate_hold(item, pending)
                    index, data = self._history_for_update()
                    data.setdefault("unresolved_side_effects", {})[item_id] = pending
                    data.setdefault("reconciliation", {})[item_id] = rec["outcome"]
                    self._publish_history(index, data)
                    self.manual_confirmation_items[item_id] = pending
            return rec

        if not run_id or raw_receipt.get("runner_started") is not True:
            return _hold("B2_UNCERTAIN_ACTION_WITHOUT_STARTED_RUN")
        if episode.get("session_id") != session_id or episode.get("goal_spec_id") != item_id:
            return _hold("B2_PRACTICE_SESSION_IDENTITY_MISMATCH")
        owner = self.application_service or host or self.host
        revalidate_terminal = getattr(owner, "revalidate_terminal_evidence", None)
        if not callable(revalidate_terminal):
            return _hold("B2_CANONICAL_EVIDENCE_OWNER_REQUIRED")
        try:
            receipt = revalidate_terminal(run_id, expected_receipt=raw_receipt)
        except (OSError, ValueError, RuntimeError) as exc:
            return _hold(f"B2_RECONCILE_RECEIPT_INVALID:{exc}")
        truth = terminal_receipt_truth(receipt)
        source = {
            "item_id": item_id, "plan_content_hash": self.definition["content_hash"],
            "reversibility": policy["reversibility"], "recorded_at_ms": int(time.time() * 1000),
            "requires_human_confirmation": True, "retry_count": retries_used,
            "run_id": run_id, "receipt_hash": _hash(receipt), "canonical_receipt": receipt,
            "practice_session_id": session_id, "practice_episode_id": episode_id,
            "practice_episode_hash": episode_hash, "reason": MANUAL_HOLD,
        }
        if not (truth["canonical_terminal"] and truth["body_clean"]):
            return _hold("B2_TERMINAL_RELEASE_UNCONFIRMED", truth_obj=truth)
        session_state = str((session_snapshot or {}).get("state", "")).strip().upper()
        if session_state in {"TAKEN_OVER", "EMERGENCY_STOPPED", "CANCELLED"}:
            return _hold(f"B2_RECONCILE_BLOCKED_BY_{session_state}", truth_obj=truth)
        if policy["reconcile_wait_ms"] > 0:
            time.sleep(policy["reconcile_wait_ms"] / 1000.0)
        try:
            _, scene, timing = self._acquire_fresh_scene(host=host)
        except (OSError, ValueError, RuntimeError):
            return _hold("B2_UNKNOWN_SIDE_EFFECT_MANUAL_CONFIRM_REQUIRED", truth_obj=truth)
        return self._settle_observation(item, source, scene, timing, hold=_hold)

    def _settle_observation(self, item, source, scene, timing, *, hold):
        def _hold(reason, **details):
            # During reload the existing CAS record remains authoritative.
            if hold is not None:
                return hold(reason, **details)

        item_id, kind = item["item_id"], item["completion"]["kind"]
        receipt, run_id = source["canonical_receipt"], source["run_id"]
        truth = terminal_receipt_truth(receipt)
        policy = _item_reconciliation_policy(item)
        retries_used = source["retry_count"]
        session_id, episode_id = source["practice_session_id"], source["practice_episode_id"]
        episode_hash = source["practice_episode_hash"]
        manifest = (scene.get("perception") or {}).get("frame_manifest") or {}
        run_started = receipt.get("run_started_monotonic")
        cap_mono = manifest.get("captured_at_monotonic")
        if not (type(run_started) in (int, float) and type(cap_mono) in (int, float)
                and cap_mono > run_started > 0):
            return _hold("B2_RECONCILE_OBSERVATION_PRECEDES_ACTION", truth_obj=truth, frame_id=scene.get("frame_id"))
        if policy["in_progress_scene_path"]:
            in_prog_found, in_prog_val = read_scene_path(scene, policy["in_progress_scene_path"])
            if not in_prog_found or in_prog_val is True:
                return _hold("B2_UNCERTAIN_ACTION_STILL_IN_PROGRESS", truth_obj=truth, frame_id=scene.get("frame_id"))
        if kind not in {"ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
            return _hold("B2_UNKNOWN_SIDE_EFFECT_NO_OBSERVABLE_PREDICATE", truth_obj=truth, frame_id=scene.get("frame_id"))
        norm_pred = normalize_scene_state_predicate(item["completion"]["predicate"])
        if norm_pred.scope != "scene":
            return _hold("B2_UNKNOWN_SIDE_EFFECT_BOUND_TARGET_UNSUPPORTED", truth_obj=truth, frame_id=scene.get("frame_id"))
        found, actual = read_scene_path(scene, norm_pred.scene_path)
        if not found:
            return _hold("B2_UNKNOWN_SIDE_EFFECT_MANUAL_CONFIRM_REQUIRED", truth_obj=truth, frame_id=scene.get("frame_id"))
        if scene_state_satisfies_predicate(scene, norm_pred):
            evidence = {
                "kind": kind,
                "run_id": run_id,
                "canonical_receipt": receipt,
                "receipt_hash": _hash(receipt),
                "source_sha256": receipt["source_blueprint_sha256"],
                "truth": truth,
                "effect_classification": "UNKNOWN",
                "reconciliation_outcome": FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED,
                "reconciliation_scene": deepcopy(scene),
                "reconciliation_scene_hash": _evidence_hash(scene),
                "reconciliation_timing": deepcopy(timing),
                "verified_learning_eligible": False,
                "no_duplicate_action": True,
                "practice_session_id": session_id,
                "practice_episode_id": episode_id,
                "practice_episode_hash": episode_hash,
            }
            with self.kernel.transition_lock:
                self._complete(item_id, evidence)
                self.details[item_id]["reason"] = "B2_UNCERTAIN_ACTION_RECONCILED_ALREADY_APPLIED"
                self.details[item_id]["fact_class"] = FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED
                self.details[item_id]["reconciliation_outcome"] = FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED
                self.details[item_id]["current_condition_satisfied"] = True
                rec = {
                    "kind": "uncertain_action_reconciliation",
                    "item_id": item_id,
                    "outcome": FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED,
                    "confirmed_applied": True,
                    "retry_allowed": False,
                    "manual_confirmation_required": False,
                    "reason": "B2_UNCERTAIN_ACTION_RECONCILED_ALREADY_APPLIED",
                    "run_id": run_id,
                    "practice_session_id": session_id,
                    "practice_episode_id": episode_id,
                    "frame_id": scene.get("frame_id"),
                    "reversibility": policy["reversibility"],
                }
                self.reconciliation_log.append(rec)
            return rec
        # Fresh observation explicitly proved the target predicate is currently NOT satisfied.
        if (policy["reversibility"] == "AT_MOST_ONCE" or retries_used >= policy["max_reconcile_retries"]
                or (hold is None and policy["reversibility"] != "RETRY_IF_CONFIRMED_UNAPPLIED")):
            return _hold("B2_IRREVERSIBLE_UNKNOWN_SIDE_EFFECT_HOLD", truth_obj=truth, frame_id=scene.get("frame_id"))
        if policy["reversibility"] == "RETRY_IF_CONFIRMED_UNAPPLIED" and policy["negative_proof_predicate"] is not None:
            if not scene_state_satisfies_predicate(scene, policy["negative_proof_predicate"]):
                return _hold("B2_NEGATIVE_PROOF_UNSATISFIED_HOLD", truth_obj=truth, frame_id=scene.get("frame_id"))
        with self.kernel.transition_lock:
            self._save_single_retry({**source, "retry_count": retries_used + 1}, actor="Resident",
                                    decision=FACT_UNCERTAIN_ACTION_RETRY_ALLOWED, note=str(scene["frame_id"]))
            self._reconcile_retries[item_id] = retries_used + 1
            rec = {
                "kind": "uncertain_action_reconciliation",
                "item_id": item_id,
                "outcome": FACT_UNCERTAIN_ACTION_RETRY_ALLOWED,
                "confirmed_applied": False,
                "retry_allowed": True,
                "manual_confirmation_required": False,
                "reason": "B2_UNCERTAIN_ACTION_CONFIRMED_UNAPPLIED_RETRY_ALLOWED",
                "retry_attempt": retries_used + 1,
                "observed_value": actual,
                "run_id": run_id,
                "practice_session_id": session_id,
                "practice_episode_id": episode_id,
                "frame_id": scene.get("frame_id"),
                "reversibility": policy["reversibility"],
            }
            self.details[item_id] = {
                "reason": rec["reason"],
                "fact_class": FACT_UNCERTAIN_ACTION_RETRY_ALLOWED,
                "reconciliation_outcome": FACT_UNCERTAIN_ACTION_RETRY_ALLOWED,
                "manual_confirmation_required": False,
                "retry_attempt": retries_used + 1,
                "run_id": run_id,
                "truth": truth,
                "effect_classification": "UNKNOWN",
            }
            self.reconciliation_log.append(rec)
        return rec

    def build_practice_handoff(
        self,
        item_id,
        *,
        permission_profile,
        allowed_capability_ids=None,
        goal_intent="",
        composition_family="",
        side_effect_policy="",
        observer_ids=(),
        verification_policy=None,
        watch_goals=(),
    ):
        """Build a formal B2 -> AP1 handoff request bound to explicit PP1 permission & optional exact skill version."""
        from automation_studio.practice_control_center import (
            build_practice_goal_spec,
            build_practice_session_request_from_profile,
        )
        with self.kernel.transition_lock:
            item = self._item(item_id)
            kind = item["completion"]["kind"]
            if kind not in {"ACTION_VERIFIED", "ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
                raise TaskPlanError("B2_ACTION_CONDITION_REQUIRED")
            if self.agenda.items[item_id].state == "COMPLETED":
                raise TaskPlanError("B2_ITEM_ALREADY_HISTORICALLY_COMPLETED")
            if self.agenda.items[item_id].state not in {"READY", "IN_PROGRESS", "WAITING"}:
                raise TaskPlanError("B2_SUBTASK_NOT_READY")
        profile = permission_profile.to_dict() if hasattr(permission_profile, "to_dict") else dict(permission_profile or {})
        if not profile or profile.get("enabled") is not True:
            raise TaskPlanError("B2_EXPLICIT_PRACTICE_PERMISSION_REQUIRED")
        permitted = tuple(dict.fromkeys(str(c).strip() for c in (profile.get("capability_ids") or ()) if str(c).strip()))
        if not permitted:
            raise TaskPlanError("B2_PRACTICE_PERMISSION_CAPABILITIES_REQUIRED")
        if allowed_capability_ids is not None:
            requested_caps = tuple(dict.fromkeys(str(c).strip() for c in allowed_capability_ids if str(c).strip()))
            if not requested_caps or not set(requested_caps).issubset(set(permitted)):
                raise TaskPlanError("B2_ALLOWED_CAPABILITIES_EXCEED_PERMISSION")
            chosen_caps = requested_caps
        else:
            chosen_caps = permitted
        bound_info = self.verify_skill_binding(item, allowed_capability_ids=chosen_caps)
        if bound_info is not None:
            eff_intent = str(goal_intent or "").strip() or bound_info["goal_intent"]
            eff_family = str(composition_family or "").strip() or bound_info["composition_family"]
            eff_policy = str(side_effect_policy or "").strip() or bound_info["side_effect_policy"]
        else:
            eff_intent, eff_family, eff_policy = self._infer_goal_context_from_registry(
                item,
                allowed_capability_ids=chosen_caps,
                goal_intent=goal_intent,
                composition_family=composition_family,
                side_effect_policy=side_effect_policy,
            )
        if not eff_intent:
            raise TaskPlanError("B2_PRACTICE_GOAL_INTENT_UNRESOLVED")
        if eff_policy not in set(profile.get("allowed_side_effect_policies") or ()):
            raise TaskPlanError("B2_PRACTICE_SIDE_EFFECT_NOT_AUTHORIZED")
        if kind in {"ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
            pred = deepcopy(item["completion"]["predicate"])
            goal_predicate = {"kind": "scene_state_predicate", **pred}
        else:
            eff_sig = (bound_info or {}).get("effect_signature") or {}
            if not eff_sig.get("scene_path"):
                raise TaskPlanError("B2_ACTION_VERIFIED_EFFECT_PREDICATE_REQUIRED")
            goal_predicate = {
                "kind": "scene_state_predicate",
                "scene_path": eff_sig["scene_path"],
                "operator": eff_sig.get("operator") or "eq",
                "expected": deepcopy(eff_sig.get("expected")),
                "require_fresh": True,
            }
        required_revisions = ({bound_info["capability_id"]: bound_info["revision"]} if bound_info is not None else None)
        required_terminal_key = bound_info["entry_key"] if bound_info is not None else ""
        goal_spec = build_practice_goal_spec(
            goal_spec_id=item_id,
            goal_predicate=goal_predicate,
            goal_intent=eff_intent,
            composition_family=eff_family,
            side_effect_policy=eff_policy,
            capability_ids=chosen_caps,
            require_fresh=True,
            verification_policy=verification_policy,
            required_capability_revisions=required_revisions,
            required_terminal_entry_key=required_terminal_key,
        )
        goals_list = [goal_spec]
        for raw_watch in list(watch_goals or ()):
            if isinstance(raw_watch, dict):
                w = deepcopy(raw_watch)
                w.setdefault("goal_intent", eff_intent)
                w.setdefault("composition_family", eff_family)
                w.setdefault("side_effect_policy", eff_policy)
                w.setdefault("capability_ids", list(chosen_caps))
                w.setdefault("require_fresh", True)
                goals_list.append(w)
        request = build_practice_session_request_from_profile(
            profile,
            goals=goals_list,
            session_name=f"TaskAgenda · {item['title']}",
            completion_policy="stepwise_verified_goal",
        )
        if observer_ids:
            request["observer_ids"] = list(observer_ids)
        return {
            "item_id": item_id,
            "request": request,
            "bound_capability": bound_info,
            "allowed_capability_ids": list(chosen_caps),
        }

    def accept_practice_episode(self, item_id, *, session_snapshot, episode, host=None):
        """Verify full AP1/AP2 causal & cleanup evidence via canonical owner and advance only when VERIFIED."""
        from automation_studio.activity_ledger import safe_sha256_payload
        with self.kernel.transition_lock:
            item = self._item(item_id)
            kind = item["completion"]["kind"]
            if kind not in {"ACTION_VERIFIED", "ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
                raise TaskPlanError("B2_ACTION_CONDITION_REQUIRED")
            if self.agenda.items[item_id].state == "COMPLETED":
                return True
            if not isinstance(session_snapshot, dict) or not isinstance(episode, dict):
                raise TaskPlanError("B2_PRACTICE_EVIDENCE_OBJECT_REQUIRED")
            session_id = str(session_snapshot.get("session_id", "")).strip()
            episode_id = str(episode.get("episode_id", "")).strip()
            episode_hash = str(episode.get("content_hash", "")).strip()
            if not session_id or episode.get("session_id") != session_id:
                self.details[item_id] = {
                    "reason": "B2_PRACTICE_SESSION_IDENTITY_MISMATCH",
                    "practice_session_id": session_id,
                    "effect_classification": "UNKNOWN",
                }
                raise TaskPlanError("B2_PRACTICE_SESSION_IDENTITY_MISMATCH")
            run = episode.get("canonical_run") if isinstance(episode.get("canonical_run"), dict) else {}
            run_id = str(run.get("run_id", "")).strip()
            raw_receipt = run.get("terminal_receipt") if isinstance(run.get("terminal_receipt"), dict) else {}
            post_section = episode.get("postcondition") if isinstance(episode.get("postcondition"), dict) else {}
            raw_post = post_section.get("verification") if isinstance(post_section.get("verification"), dict) else None
            # Reject AP2 summary_only / stripped payloads explicitly: summaries are never causal proof.
            if (not episode_id or not episode_hash or not run_id
                    or "terminal_control" not in raw_receipt
                    or not isinstance(raw_post, dict)
                    or not isinstance(raw_post.get("causal_verification"), dict)
                    or not isinstance(raw_post.get("verification_contract"), dict)):
                effect_class = canonical_effect_classification(raw_receipt, postcondition_verification=raw_post)
                self.details[item_id] = {
                    "reason": "B2_AP2_SUMMARY_OR_INCOMPLETE_CAUSAL_PROOF",
                    "run_id": run_id,
                    "practice_session_id": session_id,
                    "practice_episode_id": episode_id,
                    "effect_classification": effect_class,
                    "complete_causal_proof": False,
                }
                return False
            if (post_section.get("verification_hash")
                    and post_section.get("verification_hash") != safe_sha256_payload(raw_post)):
                raise TaskPlanError("B2_PRACTICE_POSTCONDITION_HASH_MISMATCH")
            owner = self.application_service or host or self.host
            revalidate_terminal = getattr(owner, "revalidate_terminal_evidence", None)
            if not callable(revalidate_terminal):
                raise TaskPlanError("B2_CANONICAL_EVIDENCE_OWNER_REQUIRED")
            receipt = revalidate_terminal(run_id, expected_receipt=raw_receipt)
            truth = terminal_receipt_truth(receipt, postcondition_verification=raw_post)
            effect_class = canonical_effect_classification(receipt, postcondition_verification=raw_post)
            self.details[item_id] = {
                "reason": "B2_CANONICAL_EFFECT_" + truth["effect_state"],
                "run_id": run_id,
                "practice_session_id": session_id,
                "practice_episode_id": episode_id,
                "truth": truth,
                "effect_classification": effect_class,
                "body_clean": bool(truth["body_clean"]),
            }
            if not (truth["canonical_terminal"] and truth["execution_succeeded"]
                    and truth["body_clean"] and truth["effect_state"] == "VERIFIED"):
                return False
            post_owner = (
                self.application_service
                if callable(getattr(self.application_service, "revalidate_postcondition_evidence", None))
                else (host or self.host)
            )
            revalidate_post = getattr(post_owner, "revalidate_postcondition_evidence", None)
            if not callable(revalidate_post):
                raise TaskPlanError("B2_POSTCONDITION_OWNER_REQUIRED")
            revalidated_post = revalidate_post(run_id, expected_verification=raw_post)
            truth = terminal_receipt_truth(receipt, postcondition_verification=revalidated_post)
            effect_class = canonical_effect_classification(receipt, postcondition_verification=revalidated_post)
            if not (truth["canonical_terminal"] and truth["execution_succeeded"]
                    and truth["body_clean"] and truth["effect_state"] == "VERIFIED"):
                self.details[item_id].update(reason="B2_CANONICAL_EFFECT_" + truth["effect_state"], truth=truth, effect_classification=effect_class)
                return False
            proof = revalidated_post.get("causal_verification", {})
            before_timing = proof.get("before_timing", {})
            after_timing = proof.get("after_timing", {})
            if (not isinstance(before_timing, dict) or before_timing.get("is_current") is not True
                    or not isinstance(after_timing, dict) or after_timing.get("is_current") is not True):
                self.details[item_id]["reason"] = "B2_CAUSAL_TIMING_NOT_CURRENT"
                raise TaskPlanError("B2_CAUSAL_TIMING_NOT_CURRENT")
            bound_payload = None
            if item.get("skill_binding"):
                bound_info = self.verify_skill_binding(item)
                entry_keys = list((episode.get("proposal") or {}).get("capability_entry_keys") or ())
                cid = bound_info["capability_id"]
                expected_key = bound_info["entry_key"]
                if (not entry_keys or entry_keys[-1] != expected_key
                        or any(k.startswith(cid + "@") and k != expected_key for k in entry_keys)):
                    self.details[item_id]["reason"] = f"B2_SKILL_BINDING_EXECUTION_MISMATCH:{expected_key}"
                    raise TaskPlanError(f"B2_SKILL_BINDING_EXECUTION_MISMATCH:{expected_key}")
                bound_payload = {
                    k: bound_info[k]
                    for k in ("capability_id", "revision", "entry_key", "content_hash", "registry_revision", "blueprint_sha256")
                }
            after_scene = None
            if kind in {"ACTION_THEN_SCENE", "SCENE_PREDICATE"}:
                if not _predicate_matches_contract(item["completion"]["predicate"], revalidated_post.get("verification_contract")):
                    self.details[item_id]["reason"] = "B2_POSTCONDITION_CONTRACT_MISMATCH"
                    raise TaskPlanError("B2_POSTCONDITION_CONTRACT_MISMATCH")
                after_scene = deepcopy(revalidated_post.get("scene_state", {}))
                if proof.get("after_scene_hash") != _evidence_hash(after_scene):
                    raise TaskPlanError("B2_CAUSAL_AFTER_SCENE_MISMATCH")
                try:
                    self._predicate(after_scene, item["completion"]["predicate"], verified_timing=after_timing)
                except (ValueError, RuntimeError) as exc:
                    self.details[item_id] = {
                        "reason": str(exc),
                        "run_id": run_id,
                        "practice_session_id": session_id,
                        "practice_episode_id": episode_id,
                        "truth": truth,
                        "effect_classification": effect_class,
                    }
                    raise
            evidence = {
                "kind": kind,
                "run_id": run_id,
                "canonical_receipt": receipt,
                "receipt_hash": _hash(receipt),
                "postcondition_verification": revalidated_post,
                "postcondition_verification_hash": _hash(revalidated_post),
                **({"after_scene": after_scene} if after_scene is not None else {}),
                "source_sha256": receipt["source_blueprint_sha256"],
                "truth": truth,
                "effect_classification": effect_class,
                "execution_settings": receipt.get("execution_settings", {}),
                "causal_evidence_ref": str(proof.get("evidence_ref", "")),
                "practice_session_id": session_id,
                "practice_episode_id": episode_id,
                "practice_episode_hash": episode_hash,
                **({"bound_capability": bound_payload} if bound_payload is not None else {}),
            }
            self._complete(item_id, evidence)
            return True

    def exploration_request(self, item_id, profile, target, *, rejected_run=""):
        from automation_studio.learned_capability_manifest import load_learned_capability_manifest

        item = self._item(item_id)
        predicate = item["completion"].get("predicate", {})
        binding = item.get("skill_binding")
        if rejected_run:
            if not binding or item["completion"]["kind"] != "ACTION_THEN_SCENE":
                return None
            verified = self.verify_skill_binding(item, allowed_capability_ids=profile["capability_ids"])
            if verified["composition_family"] != "verified_key_sequence":
                return None
            receipt = self.host.revalidate_terminal_evidence(rejected_run)
            truth = terminal_receipt_truth(receipt)
            if not truth["body_clean"] or truth["effect_state"] != "REJECTED":
                return None
        elif binding or item["completion"]["kind"] != "SCENE_PREDICATE":
            return None
        if predicate.get("expected") is not True or predicate.get("operator") not in ("eq", "=="):
            return None
        repo = self.registry_repository
        candidates = {}
        for row in repo.synchronize(persist=False)["entries"]:
            cid = row["capability_id"]
            app = row["applicability"]
            affordance = app.get("action_affordance") or {}
            effect = row["effect_signature"]
            if (cid not in profile["capability_ids"] or not row.get("enabled", True) or row["admission_state"] != "approved"
                    or app.get("composition_family") != "verified_atomic_side_effect"
                    or affordance.get("kind") != "body_vocabulary_key_press"
                    or affordance.get("postcondition_verified_before_admission") is not True
                    or row["side_effect_policy"] != "SEND_INPUT" or effect.get("expected") is not True
                    or effect.get("operator") not in ("eq", "==") or not effect.get("scene_path")):
                continue
            manifest = load_learned_capability_manifest(repo.root / row["manifest_relative_path"])
            if any(p["kind"] not in {"environment_contract", "side_effect_policy"} for p in manifest.preconditions):
                continue
            if cid in candidates or len(candidates) == 6:
                return None
            candidates[cid] = dict(ref=row["entry_key"] + "#" + row["content_hash"],
                revision=row["revision"], path=effect["scene_path"], key=affordance["physical_control"],
                environment=app["environment_contract_id"], scope=app.get("learning_scope_id"),
                intent=row["intent_family"])
        if (not candidates or predicate["scene_path"] in candidates
                or len({v["key"] for v in candidates.values()}) != len(candidates)
                or len({v["intent"] for v in candidates.values()}) != 1
                or len({v["path"] for v in candidates.values()} | {predicate["scene_path"]}) != len(candidates)+1):
            return None
        budget = profile["budget"]
        controls = {}
        if not rejected_run and len(candidates) >= 5:
            _, scene, _ = self._acquire_fresh_scene()
            perception = scene.get("perception", {})
            if perception.get("survey_error"):
                raise TaskPlanError(str(perception["survey_error"]))
            survey = perception.get("survey")
            if survey is not None:
                from automation_studio.temporal_scene_state import CARDINAL_TARGET_DIRECTIONS
                controls = survey["controls"]
                if (not isinstance(controls, dict) or set(controls) != set(CARDINAL_TARGET_DIRECTIONS)
                        or not all(isinstance(key, str) for key in controls.values()) or len(set(controls.values())) != 4
                        or not set(controls.values()) <= {r["key"] for r in candidates.values()}):
                    raise TaskPlanError("SURVEY_APPROVED_DIRECTIONS_REQUIRED")
        return dict(item_id=item_id, predicate=predicate, candidates=candidates, controls=controls,
                    excluded_paths=[binding] if rejected_run else [], rejected_run=rejected_run,
                    max_actions=min(86, budget["max_actions"]), max_ms=min(120000, budget["max_session_duration_ms"]),
                    target=list(target), profile_hash=profile["content_hash"], plan_hash=self.definition["content_hash"],
                    execution_authorized=False)

    def explore_switches(self, review, profile, target, state_dir):
        from automation_studio.practice_control_center import build_practice_goal_spec, build_practice_session_request_from_profile
        from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
        from automation_studio.self_authoring_behavior import propose_discovered_interaction

        item = self.next_ready_subtask()
        if (not item or self.manual_confirmation_items or
                self.exploration_request(item["item_id"], profile, target, rejected_run=review["rejected_run"]) != review):
            raise TaskPlanError("EXPLORATION_REVIEW_STALE")
        choices = review["candidates"]
        revisions = {cid: c["revision"] for cid, c in choices.items()}
        goal = build_practice_goal_spec(goal_spec_id=item["item_id"], goal_predicate={
            "kind": "scene_state_predicate", **review["predicate"]},
            goal_intent=next(iter(choices.values()))["intent"], composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT", capability_ids=list(choices), required_capability_revisions=revisions)
        request = build_practice_session_request_from_profile(profile, goals=[goal], requested_budget={
            **profile["budget"], "max_actions": review["max_actions"], "max_session_duration_ms": review["max_ms"]})
        experiment = dict(candidates=choices, run_ids=[], released=None, controls=review["controls"])
        with self.kernel.transition_lock:
            if self.practice_stop_reason:
                raise TaskPlanError(self.practice_stop_reason)
            start = self.practice_session_service.start(request, expected_target=target, _experiment=experiment)
            if not start.accepted:
                raise TaskPlanError(start.reason)
            self.practice_session_id = start.session["session_id"]
        end = self.practice_session_service.wait_terminal(timeout_s=review["max_ms"]/1000 + 2)
        if not end["terminal"]:
            self.request_practice_stop("stop")
            raise TaskPlanError("EXPLORATION_TIMEOUT")
        proposal_id = ""
        if experiment["controls"]:
            done = (end["state"] == "COMPLETED" and experiment["released"] is True
                    and not self.practice_stop_reason and self._observe_item_if_satisfied(item["item_id"]))
            reason = self.practice_stop_reason or end["reason"]
            if not done and reason == "SURVEY_TARGET_OBSERVED":
                reason = "SURVEY_GOAL_NOT_CONFIRMED"
            return dict(stop_reason=reason, stopped_item="" if done else item["item_id"],
                        survey=experiment.get("survey", {}), projection=self.task_status_projection(),
                        assistance=None if done else dict(reason=reason, goal=review["predicate"]["scene_path"]),
                        terminal_input_release_confirmed=experiment["released"],
                        sessions=[dict(session_id=self.practice_session_id, state=end["state"],
                                       reason=reason, run_ids=experiment["run_ids"])])
        if "discovery" in experiment and not self.practice_stop_reason:
            draft = propose_discovered_interaction(
                dict(experiment["discovery"], choices=choices, replaces=review["excluded_paths"],
                     rejected_run=review["rejected_run"]), repository=self.registry_repository,
                store=BlueprintPatchProposalStore(state_dir),
                target=Path(state_dir).parent / "generated_blueprints" / (self.practice_session_id + ".blueprint_v2.json"))
            proposal_id = draft["proposal_id"]
        return dict(stop_reason=end["reason"], proposal_id=proposal_id, stopped_item=item["item_id"],
                    terminal_input_release_confirmed=experiment["released"], projection=self.task_status_projection(),
                    sessions=[dict(session_id=self.practice_session_id, reason=end["reason"], state=end["state"],
                                   run_ids=experiment["run_ids"], terminal_input_release_confirmed=experiment["released"])])

    def request_practice_stop(self, command):
        """Stop this progression, including the gap between two AP1 sessions."""
        with self.kernel.transition_lock:
            self.practice_stop_reason = "B2_AGENDA_" + command.upper()
            session_id = self.practice_session_id
        if session_id:
            control = {"stop": self.practice_session_service.cancel,
                       "takeover": self.practice_session_service.takeover,
                       "emergency_stop": self.practice_session_service.emergency_stop}
            control[command](session_id=session_id)

    def advance_with_practice(
        self,
        *,
        permission_profile,
        allowed_capability_ids=None,
        max_subtasks=None,
        session_timeout_s=30.0,
        goal_intent="",
        composition_family="",
        side_effect_policy="",
        observer_ids=(),
        verification_policy=None,
        watch_goals=(),
        reconcile_world=True,
        allow_reconcile_uncertain=True,
        expected_target=None,
    ):
        """Autonomously progress READY subtasks through AP1 + unique Runner + verified causal evidence."""
        if self.practice_session_service is None:
            raise TaskPlanError("B2_PRACTICE_SESSION_SERVICE_REQUIRED")
        profile = permission_profile.to_dict() if hasattr(permission_profile, "to_dict") else dict(permission_profile or {})
        if not profile or profile.get("enabled") is not True:
            raise TaskPlanError("B2_EXPLICIT_PRACTICE_PERMISSION_REQUIRED")
        total_subtasks = sum(1 for i in self.definition["items"] if i["kind"] == "SUBTASK")
        limit = total_subtasks if max_subtasks is None else max(1, int(max_subtasks))
        max_iterations = max(limit * 3, limit + 4)
        host_ref = self.host or getattr(self.practice_session_service, "_host", None)
        pinned_target = None
        if callable(getattr(host_ref, "reresolve_window_target", None)):
            snap = dict(host_ref.reresolve_window_target(reason="b2_task_agenda_advance_start") or {})
            if snap.get("status") != "BOUND_RESOLVED":
                raise TaskPlanError("B2_WINDOW_TARGET_NOT_RESOLVED")
            pinned_target = (
                str(snap.get("active_profile_id", "")),
                int(snap.get("binding_generation", 0) or 0),
                int(snap.get("window_generation", 0) or 0),
            )
            if expected_target is not None and expected_target != pinned_target:
                raise TaskPlanError("B2_WINDOW_TARGET_GENERATION_CHANGED")
        completed_items = []
        sessions = []
        reconciliations = []
        preemption_events = []
        reopened_items = []
        interrupt_to_resume_ms = []
        manual_confirmation_required = False
        stopped_item = ""
        stop_reason = ""
        rejected_run = ""
        completed_budget = 0
        spent_actions = spent_failures = 0
        started = time.monotonic()
        for _ in range(max_iterations):
            if self.practice_stop_reason:
                stop_reason = self.practice_stop_reason
                break
            if max_subtasks is not None and completed_budget >= limit:
                break
            if pinned_target is not None and callable(getattr(host_ref, "reresolve_window_target", None)):
                current_snap = dict(host_ref.reresolve_window_target(reason="b2_task_agenda_subtask_gate") or {})
                current_target = (
                    str(current_snap.get("active_profile_id", "")),
                    int(current_snap.get("binding_generation", 0) or 0),
                    int(current_snap.get("window_generation", 0) or 0),
                )
                if current_snap.get("status") != "BOUND_RESOLVED" or current_target != pinned_target:
                    reason = "B2_WINDOW_TARGET_GENERATION_CHANGED"
                    probe_item = None if self.manual_confirmation_items else self.next_ready_subtask()
                    target_id = probe_item["item_id"] if probe_item is not None else ""
                    if target_id:
                        with self.kernel.transition_lock:
                            self.details[target_id] = {"reason": reason, "effect_classification": "UNKNOWN"}
                    stopped_item, stop_reason = target_id, reason
                    break
            if reconcile_world:
                has_completed_observable = any(
                    i["kind"] == "SUBTASK"
                    and i["completion"]["kind"] in {"SCENE_PREDICATE", "ACTION_THEN_SCENE"}
                    and self.agenda.items[i["item_id"]].state == "COMPLETED"
                    for i in self.definition["items"]
                )
                if has_completed_observable or self.manual_confirmation_items:
                    try:
                        world_rec = self.reconcile_world_state(host=host_ref)
                    except (OSError, ValueError, RuntimeError) as exc:
                        if self.manual_confirmation_items:
                            stopped_item = next(iter(self.manual_confirmation_items))
                            manual_confirmation_required = True
                            stop_reason = MANUAL_HOLD
                        else:
                            stop_reason = str(exc)
                        break
                    reconciliations.append(world_rec)
                    for rid in world_rec["regressed_items"]:
                        if rid not in reopened_items:
                            reopened_items.append(rid)
            if self.manual_confirmation_items:
                stopped_item = next(iter(self.manual_confirmation_items))
                manual_confirmation_required, stop_reason = True, MANUAL_HOLD
                break
            item = self.next_ready_subtask()
            if item is None:
                break
            item_id = item["item_id"]
            kind = item["completion"]["kind"]
            if kind == "OBSERVATION_ONLY":
                try:
                    self.observe(item_id)
                except (OSError, ValueError, RuntimeError) as exc:
                    stopped_item, stop_reason = item_id, str(exc)
                    break
                completed_items.append(item_id)
                completed_budget += 1
                continue
            if kind == "SCENE_PREDICATE":
                try:
                    already_ok = self._observe_item_if_satisfied(item_id, host=host_ref)
                except (OSError, ValueError, RuntimeError) as exc:
                    with self.kernel.transition_lock:
                        self.details[item_id] = {"reason": str(exc), "effect_classification": "UNKNOWN"}
                    stopped_item, stop_reason = item_id, str(exc)
                    break
                if already_ok:
                    completed_items.append(item_id)
                    completed_budget += 1
                    continue
            if kind == "MANUAL_REVIEW":
                with self.kernel.transition_lock:
                    self.details[item_id] = {"reason": "B2_WAITING_MANUAL_REVIEW"}
                stopped_item, stop_reason = item_id, "B2_WAITING_MANUAL_REVIEW"
                break
            try:
                handoff = self.build_practice_handoff(
                    item_id,
                    permission_profile=profile,
                    allowed_capability_ids=allowed_capability_ids,
                    goal_intent=goal_intent,
                    composition_family=composition_family,
                    side_effect_policy=side_effect_policy,
                    observer_ids=observer_ids,
                    verification_policy=verification_policy,
                    watch_goals=watch_goals,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                with self.kernel.transition_lock:
                    self.details[item_id] = {
                        "reason": str(exc),
                        "effect_classification": "UNKNOWN",
                        **({"missing_skill_binding": deepcopy(item["skill_binding"])} if item.get("skill_binding") else {}),
                    }
                stopped_item, stop_reason = item_id, str(exc)
                break
            with self.kernel.transition_lock:
                if self.practice_stop_reason:
                    stopped_item, stop_reason = item_id, self.practice_stop_reason
                    break
                if expected_target is not None:
                    # One user-approved budget across all AP1 handoffs, including repairs.
                    budget = handoff["request"]["requested_budget"]
                    budget["max_actions"] -= spent_actions
                    budget["max_failures"] -= spent_failures
                    budget["max_session_duration_ms"] -= int((time.monotonic() - started) * 1000)
                    if budget["max_actions"] < 1 or budget["max_failures"] < 0 or budget["max_session_duration_ms"] < 1:
                        stopped_item, stop_reason = item_id, "B2_AGENDA_PERMISSION_BUDGET_EXHAUSTED"
                        break
                self._begin(item_id, "B2_WAITING_AP1_PRACTICE_SESSION")
                if item_id in self._single_retries:
                    self._claim_single_retry(item_id)
                    handoff["request"]["requested_budget"]["max_actions"] = 1
                start_result = self.practice_session_service.start(handoff["request"], expected_target=pinned_target)
                if start_result.accepted:
                    self.practice_session_id = start_result.session["session_id"]
            if not getattr(start_result, "accepted", False):
                reason = str(getattr(start_result, "reason", "") or "B2_AP1_SESSION_REJECTED")
                with self.kernel.transition_lock:
                    self._release_active_wait(item_id, resolution_prefix="b2.session-rejected")
                    self.details[item_id] = {"reason": reason, "effect_classification": "UNKNOWN"}
                stopped_item, stop_reason = item_id, reason
                break
            end = self.practice_session_service.wait_terminal(timeout_s=float(session_timeout_s))
            if not end["terminal"]:
                self.request_practice_stop("stop")
                while not end["terminal"]:
                    end = self.practice_session_service.wait_terminal(timeout_s=1.0)
            sid = str(end.get("session_id", ""))
            spent_actions += end["action_count"]
            spent_failures += end["failure_count"]
            with self.kernel.transition_lock:
                if sid != self.practice_session_id:
                    raise TaskPlanError("B2_PRACTICE_SESSION_IDENTITY_MISMATCH")
                self.practice_session_id = ""
            sessions.append({"item_id": item_id, "session_id": sid, "state": end.get("state"), "reason": end.get("reason")})
            projection_svc = getattr(self.practice_session_service, "_practice_episode_projection", None)
            episodes = (
                projection_svc.query(session_id=sid, limit=200, summary_only=False)["records"]
                if projection_svc is not None and sid else []
            )
            # Extract formal watch preemption events & interrupt-to-resume timing from AP2 records.
            last_preempt_at_ms = None
            for ep in episodes:
                post_v = (ep.get("postcondition") or {}).get("verification") or {}
                inter = post_v.get("interruption") if isinstance(post_v, dict) else None
                if isinstance(inter, dict) and inter.get("watch"):
                    preemption_events.append({
                        "item_id": item_id,
                        "session_id": sid,
                        "episode_id": ep.get("episode_id", ""),
                        "watch": inter.get("watch", ""),
                        "reason": inter.get("reason", ""),
                        "run_id": (ep.get("canonical_run") or {}).get("run_id", ""),
                    })
                    last_preempt_at_ms = ep.get("terminal_at_ms") or ep.get("started_at_ms")
                elif (last_preempt_at_ms is not None
                        and ep.get("goal_spec_id") == item_id
                        and (ep.get("canonical_run") or {}).get("run_id")
                        and ep.get("started_at_ms")):
                    delta = max(0, int(ep["started_at_ms"]) - int(last_preempt_at_ms))
                    interrupt_to_resume_ms.append(delta)
                    last_preempt_at_ms = None
            matching_eps = [
                ep for ep in episodes
                if ep.get("goal_spec_id") == item_id and (ep.get("canonical_run") or {}).get("run_id")
            ]
            last_ep = matching_eps[-1] if matching_eps else (episodes[-1] if episodes else None)
            receipts = [ep["canonical_run"]["terminal_receipt"] for ep in episodes
                        if (ep.get("canonical_run") or {}).get("terminal_receipt")]
            if receipts:
                sessions[-1]["run_ids"] = [r["run_id"] for r in receipts]
                sessions[-1]["terminal_input_release_confirmed"] = all(
                    r["terminal_cleanup_receipt"].get("terminal_input_release_confirmed") is True for r in receipts)
            if end.get("state") != "COMPLETED":
                with self.kernel.transition_lock:
                    self._release_active_wait(item_id, resolution_prefix="b2.session-incomplete")
                raw_receipt = ((last_ep or {}).get("canonical_run") or {}).get("terminal_receipt") or {}
                raw_post = ((last_ep or {}).get("postcondition") or {}).get("verification") or None
                if (allow_reconcile_uncertain and raw_receipt.get("runner_started") is True
                        and (end.get("state") in {"OBSERVATION_UNCERTAIN", "TAKEN_OVER", "EMERGENCY_STOPPED", "CANCELLED"}
                             or not terminal_receipt_truth(raw_receipt)["body_clean"])):
                    rec = self.reconcile_uncertain_action(
                        item_id, session_snapshot=end, episode=last_ep, host=host_ref,
                    )
                    reconciliations.append(rec)
                    if rec["confirmed_applied"]:
                        completed_items.append(item_id)
                        completed_budget += 1
                        continue
                    if rec["retry_allowed"]:
                        continue
                    manual_confirmation_required = bool(rec["manual_confirmation_required"])
                    stopped_item, stop_reason = item_id, rec["reason"]
                    break
                effect_class = (
                    canonical_effect_classification(raw_receipt, postcondition_verification=raw_post)
                    if raw_receipt else "UNKNOWN"
                )
                if (effect_class == "REJECTED" and end.get("state") == "FAILED"
                        and terminal_receipt_truth(raw_receipt)["body_clean"]):
                    rejected_run = raw_receipt["run_id"]
                reason = str(end.get("reason") or end.get("state") or "B2_AP1_SESSION_NOT_COMPLETED")
                with self.kernel.transition_lock:
                    self.details[item_id] = {
                        "reason": reason,
                        "practice_session_id": sid,
                        "practice_session_state": str(end.get("state") or ""),
                        "practice_episode_id": str((last_ep or {}).get("episode_id", "")),
                        "run_id": str(((last_ep or {}).get("canonical_run") or {}).get("run_id", "")),
                        "effect_classification": effect_class,
                    }
                stopped_item, stop_reason = item_id, reason
                break
            if not matching_eps:
                if kind == "SCENE_PREDICATE" and end.get("reason") == "PRACTICE_SESSION_ALL_GOALS_SATISFIED":
                    with self.kernel.transition_lock:
                        self._release_active_wait(item_id, resolution_prefix="b2.already-satisfied")
                    if self._observe_item_if_satisfied(item_id, host=host_ref):
                        completed_items.append(item_id)
                        completed_budget += 1
                        continue
                reason = "B2_ACTION_NOT_EXECUTED:" + str(end.get("reason") or "")
                with self.kernel.transition_lock:
                    self._release_active_wait(item_id, resolution_prefix="b2.no-action")
                    self.details[item_id] = {
                        "reason": reason,
                        "practice_session_id": sid,
                        "practice_session_state": str(end.get("state") or ""),
                        "effect_classification": "UNVERIFIED",
                    }
                stopped_item, stop_reason = item_id, reason
                break
            try:
                accepted = self.accept_practice_episode(
                    item_id,
                    session_snapshot=end,
                    episode=matching_eps[-1],
                    host=host_ref,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                with self.kernel.transition_lock:
                    self._release_active_wait(item_id, resolution_prefix="b2.accept-error")
                stopped_item, stop_reason = item_id, str(exc)
                break
            if not accepted:
                with self.kernel.transition_lock:
                    self._release_active_wait(item_id, resolution_prefix="b2.effect-not-verified")
                stopped_item = item_id
                stop_reason = str((self.details.get(item_id) or {}).get("reason") or "B2_PRACTICE_EFFECT_NOT_VERIFIED")
                break
            completed_items.append(item_id)
            completed_budget += 1
        if not stop_reason and self.practice_stop_reason:
            stop_reason = self.practice_stop_reason
        if not stop_reason and completed_budget >= max_iterations:
            stop_reason = "B2_AGENDA_REPAIR_BUDGET_EXHAUSTED"
        exploration_req = None
        if self.registry_repository and pinned_target and (rejected_run or
            stop_reason in ("B2_PRACTICE_GOAL_INTENT_UNRESOLVED", "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS")):
            try:
                exploration_req = self.exploration_request(
                    stopped_item, profile, pinned_target, rejected_run=rejected_run
                )
            except TaskPlanError as exc:
                if str(exc) == "SURVEY_CAPACITY":
                    stop_reason = "SURVEY_CAPACITY"
                else:
                    raise
        return {
            "completed_items": completed_items,
            "exploration_request": exploration_req,
            "stopped_item": stopped_item,
            "stop_reason": stop_reason,
            "sessions": sessions,
            "reconciliations": reconciliations,
            "preemption_events": preemption_events,
            "reopened_items": reopened_items,
            "interrupt_to_resume_ms": interrupt_to_resume_ms,
            "manual_confirmation_required": manual_confirmation_required,
            "projection": self.task_status_projection(),
        }

    def task_status_projection(self, *, registry=None, practice_session=None, historical_report=False, check_registry=True):
        """Read-only, path-free unified task status projection shared by Home, MCP, and Companion."""
        with self.kernel.transition_lock:
            try:
                self._current()
            except (OSError, ValueError, RuntimeError) as exc:
                self.details["session"] = {"reason": str(exc)}
            self.ec3.refresh(self.agenda.agenda_id)
            plan_items = {i["item_id"]: i for i in self.definition["items"]}
            verified_subtasks = []
            user_confirmed = []
            remaining_subtasks = []
            missing_capabilities = []
            missing_evidence = []
            current_item = None
            stop_reason = ""
            last_effect_state = ""
            last_run_id = ""
            cleanup_confirmed = None
            reports = self._reported_outcomes if historical_report else {}
            regressed = self.regressed_items | {k for k, v in reports.items() if v == FACT_WORLD_STATE_REGRESSED}
            manual = bool(self.manual_confirmation_items) or FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM in reports.values()

            reg_repo = registry or self.registry_repository
            reg_entries = None
            if reg_repo is not None and check_registry:
                try:
                    reg_entries = list(reg_repo.synchronize(persist=False).get("entries", []) or [])
                except (OSError, ValueError):
                    reg_entries = None
            reg_by_key = (
                {str(e.get("entry_key", "")): e for e in reg_entries if isinstance(e, dict)}
                if reg_entries is not None else None
            )

            for item in self.definition["items"]:
                if item["kind"] != "SUBTASK":
                    continue
                item_id = item["item_id"]
                agenda_item = self.agenda.items[item_id]
                detail = self.details.get(item_id) or {}
                ev = detail.get("evidence") if isinstance(detail.get("evidence"), dict) else {}
                kind = item["completion"]["kind"]
                binding = deepcopy(item["skill_binding"]) if item.get("skill_binding") else None
                if item_id in self.manual_confirmation_items:
                    detail = {**detail, "reason": MANUAL_HOLD}
                if agenda_item.state == "COMPLETED" and item_id not in regressed and item_id not in self.manual_confirmation_items:
                    if ev.get("decision") == "MARK_APPLIED":
                        user_confirmed.append({"item_id": item_id, "title": bounded_failure_summary_text(item["title"]),
                                               "run_id": ev["run_id"], "effect_state": "UNKNOWN"})
                        continue
                    rec_receipt = ev.get("canonical_receipt") if isinstance(ev.get("canonical_receipt"), dict) else None
                    rec_post = ev.get("postcondition_verification") if isinstance(ev.get("postcondition_verification"), dict) else None
                    eff = (
                        canonical_effect_classification(rec_receipt, postcondition_verification=rec_post)
                        if rec_receipt is not None
                        else ("VERIFIED" if kind in {"OBSERVATION_ONLY", "SCENE_PREDICATE", "MANUAL_REVIEW"} else "UNKNOWN")
                    )
                    verified_subtasks.append({
                        "item_id": item_id,
                        "title": bounded_failure_summary_text(item["title"]),
                        "completion_kind": kind,
                        "completed_at_ms": detail.get("completed_at_ms", agenda_item.completed_at_ms),
                        "run_id": str(ev.get("run_id", "")),
                        "effect_state": eff,
                        "practice_session_id": str(ev.get("practice_session_id", "")),
                    })
                    if ev.get("run_id"):
                        last_run_id = str(ev["run_id"])
                        last_effect_state = eff
                        cleanup_confirmed = bool((ev.get("truth") or {}).get("body_clean", True))
                else:
                    blocked_by = [
                        dep for dep in item["dependencies"]
                        if dep in regressed or (dep in self.agenda.items and self.agenda.items[dep].state != "COMPLETED")
                    ]
                    row = {
                        "item_id": item_id,
                        "title": bounded_failure_summary_text(item["title"]),
                        "state": ("AWAITING_CONFIRMATION" if item_id in self.manual_confirmation_items else
                                  "REGRESSED" if item_id in regressed else agenda_item.state),
                        "completion_kind": kind,
                        "dependencies": list(item["dependencies"]),
                        "blocked_by": blocked_by,
                        **({"skill_binding": binding} if binding else {}),
                    }
                    remaining_subtasks.append(row)
                    if current_item is None and not blocked_by and (
                            item_id in regressed or agenda_item.state in {"IN_PROGRESS", "WAITING", "READY"}):
                        current_item = dict(row)
                    reason_text = bounded_failure_summary_text(detail.get("reason", ""))
                    if reason_text and not stop_reason:
                        stop_reason = reason_text
                    if detail.get("effect_classification") in _EFFECT_STATES:
                        last_effect_state = detail["effect_classification"]
                    elif isinstance(detail.get("truth"), dict):
                        raw_eff = str(detail["truth"].get("effect_state", "") or "").upper()
                        if raw_eff == "VERIFIED":
                            last_effect_state = "VERIFIED"
                        elif raw_eff == "REJECTED":
                            last_effect_state = "REJECTED"
                        elif raw_eff in {"UNVERIFIED", "EFFECT_UNVERIFIED"}:
                            last_effect_state = "UNVERIFIED"
                        else:
                            last_effect_state = "UNKNOWN"
                    if detail.get("run_id"):
                        last_run_id = str(detail["run_id"])
                    if "body_clean" in detail:
                        cleanup_confirmed = bool(detail["body_clean"])
                    elif isinstance(detail.get("truth"), dict) and "body_clean" in detail["truth"]:
                        cleanup_confirmed = bool(detail["truth"]["body_clean"])
                    if not binding and kind in {"ACTION_VERIFIED", "ACTION_THEN_SCENE"}:
                        missing_capabilities.append({"item_id": item_id, "capability_id": "", "revision": "",
                                                     "reason": "SKILL_NOT_BOUND"})
                    if binding is not None and reg_by_key is not None:
                        ekey = f"{binding['capability_id']}@{binding['revision']}"
                        found = reg_by_key.get(ekey)
                        if found is None:
                            miss_reason = (
                                "SKILL_REVISION_MISMATCH"
                                if any(e.get("capability_id") == binding["capability_id"] for e in reg_entries)
                                else "SKILL_MISSING"
                            )
                            missing_capabilities.append({
                                "item_id": item_id,
                                "capability_id": binding["capability_id"],
                                "revision": binding["revision"],
                                "reason": miss_reason,
                            })
                        elif found.get("admission_state") != "approved" or not bool(found.get("enabled", True)):
                            missing_capabilities.append({
                                "item_id": item_id,
                                "capability_id": binding["capability_id"],
                                "revision": binding["revision"],
                                "reason": "SKILL_NOT_APPROVED",
                            })
                    missing_evidence.append({
                        "item_id": item_id,
                        "title": bounded_failure_summary_text(item["title"]),
                        "completion_kind": kind,
                        "reason": reason_text or ("BLOCKED_BY_DEPENDENCY" if blocked_by else f"AWAITING_{kind}"),
                    })

            if not stop_reason:
                if self._history_error:
                    stop_reason = bounded_failure_summary_text(self._history_error)
                elif (self.details.get("session") or {}).get("reason"):
                    stop_reason = bounded_failure_summary_text(self.details["session"]["reason"])
                elif isinstance(practice_session, dict) and practice_session.get("reason"):
                    stop_reason = bounded_failure_summary_text(practice_session.get("reason", ""))
                elif remaining_subtasks and current_item is not None and current_item["completion_kind"] == "MANUAL_REVIEW":
                    stop_reason = "B2_WAITING_MANUAL_REVIEW"

            reconciliation_state = ""
            if manual:
                reconciliation_state = FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM
                last_effect_state = "UNKNOWN"
            elif regressed:
                reconciliation_state = FACT_WORLD_STATE_REGRESSED
            elif reports:
                reconciliation_state = next((r for r in (FACT_UNCERTAIN_ACTION_RETRY_ALLOWED,
                    FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED, FACT_HISTORICAL_VERIFIED_RETAINED)
                    if r in reports.values()), "")
            elif self.reconciliation_log:
                last_rec = self.reconciliation_log[-1]
                if last_rec.get("kind") == "uncertain_action_reconciliation":
                    reconciliation_state = str(last_rec.get("outcome", ""))
                elif last_rec.get("regressed_items"):
                    reconciliation_state = FACT_WORLD_STATE_REGRESSED
                elif last_rec.get("retained_items"):
                    reconciliation_state = FACT_HISTORICAL_VERIFIED_RETAINED
            return {
                "available": True,
                "read_only": True,
                "execution_authority": False,
                **self._history_identity(),
                "plan_title": bounded_failure_summary_text(self.definition["goal"]["title"]),
                "session_status": self.session.status,
                "history_status": self.history_status,
                "history_reason": bounded_failure_summary_text(self.history_reason),
                "current_item": current_item,
                "verified_subtasks": verified_subtasks,
                "remaining_subtasks": remaining_subtasks,
                "verified_count": len(verified_subtasks),
                "user_confirmed_subtasks": user_confirmed,
                "total_subtasks": len(verified_subtasks) + len(remaining_subtasks) + len(user_confirmed),
                "all_subtasks_verified": bool(verified_subtasks) and not (remaining_subtasks or user_confirmed or manual),
                "stop_reason": MANUAL_HOLD if self.manual_confirmation_items else stop_reason,
                "last_effect_state": last_effect_state,
                "last_run_id": last_run_id,
                "cleanup_confirmed": None if manual and historical_report else cleanup_confirmed,
                "missing_capabilities": missing_capabilities,
                "missing_evidence": missing_evidence,
                "retained_verified_items": [v["item_id"] for v in verified_subtasks],
                "regressed_items": sorted(regressed),
                "manual_confirmation_required": manual,
                "unresolved_side_effects": [
                    {"title": bounded_failure_summary_text(plan_items[k]["title"]),
                     "history_revision": self._history_revision, "reason": bounded_failure_summary_text(h["reason"]),
                     **{field: h[field] for field in ("item_id", "run_id", "receipt_hash", "recorded_at_ms",
                                                     "reversibility")}}
                    for k, h in self.manual_confirmation_items.items()],
                "reconciliation_state": reconciliation_state,
            }


    def cancel(self):
        if self.session.status not in TERMINAL_STATES:
            self.kernel.cancel(self.session.session_id)
        self.ec3.refresh(self.agenda.agenda_id)

    def snapshot(self):
        with self.kernel.transition_lock:
            try: self._current()
            except (OSError, ValueError, RuntimeError) as exc: self.details["session"] = {"reason": str(exc)}
            self.ec3.refresh(self.agenda.agenda_id)
            return {"plan_id": self.definition["plan_id"], "plan_revision": self.definition["revision"],
                "plan_hash": self.definition["content_hash"], "session_id": self.session.session_id,
                "session_status": self.session.status, "agenda": self.agenda.to_dict(), "details": deepcopy(self.details),
                "process_local": False, "session_process_local": True, "session_restored": False,
                "execution_authorization_restored": False, "completion_is_historical": True, "automatic_execution": False,
                "history": {"status": self.history_status, "reason": self.history_reason,
                    "revision": self._history_revision, "restored_count": len(self.restored_items),
                    "completed_count": len(self._history_records)}}


def read_active_project_task_summary(state_dir, *, registry=None, practice_session=None):
    """Read-only unified projection of the active Project's selected TaskPlan + durable history."""
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    if not state_dir:
        return {"available": False, "read_only": True, "execution_authority": False, "reason": "NO_STATE_DIR"}
    try:
        home = KoyoriProjectHomeStore(Path(state_dir)).load()
        entry = next((e for e in home.entries if e.project_id == home.active_project_id), None)
        if entry is None:
            return {"available": False, "read_only": True, "execution_authority": False, "reason": "NO_ACTIVE_PROJECT"}
        service = ProjectTaskPlanService(entry.manifest_path)
        if service.selected() is None:
            return {"available": False, "read_only": True, "execution_authority": False, "reason": "NO_SELECTED_TASK_PLAN"}
        agenda = ProjectTaskAgenda(service, registry_repository=registry)
        return agenda.task_status_projection(registry=registry, practice_session=practice_session, historical_report=True)
    except (OSError, ValueError, RuntimeError) as exc:
        return {
            "available": False,
            "read_only": True,
            "execution_authority": False,
            "reason": bounded_failure_summary_text(str(exc)),
        }
