from __future__ import annotations

"""Loopback-only typed control plane for the long-lived Koyori Resident process.

This module is deliberately a *control surface*, not an execution surface.  It
owns a small authenticated loopback protocol and translates a fixed allowlist
of commands into already-existing ResidentApplicationHost / ResidentRequestInbox
APIs.  It never constructs RuntimePlan, Runner, Executor, InputOwnership, or
input backends and it cannot execute arbitrary Python or shell commands.
"""

from dataclasses import asdict, dataclass, is_dataclass
from copy import deepcopy
import json
import os
from pathlib import Path
import secrets
import socket
import threading
from automation_studio.background_work_diagnostics import background_work, observe_background_work
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_LIVE_AUTO,
    COMMAND_CANCEL,
    COMMAND_PAUSE,
    COMMAND_RESUME,
    COMMAND_STOP,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.practice_permission import (
    PracticePermissionAdmissionRequest,
    PracticePermissionError,
    PracticePermissionService,
)
from automation_studio.supervised_autonomous_practice import (
    PracticeSessionRequest,
    SupervisedAutonomousPracticeSessionService,
)
from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeProjectionService
from automation_studio.practice_learning_feedback import PracticeLearningFeedbackService
from automation_studio.activity_ledger import (
    AUTHORITY_EXPLICIT_HUMAN_ADMISSION,
    AUTHORITY_EXPLICIT_HUMAN_REVIEW,
    AUTHORITY_PRODUCT_REQUEST,
    EVENT_BLUEPRINT_MATERIALIZED,
    EVENT_CAPABILITY_ADMISSION_COMMITTED,
    EVENT_GOAL_DISPOSITION,
    EVENT_GOAL_SUBMITTED,
    EVENT_HUMAN_REVIEW_COMMITTED,
    EVENT_SEMANTIC_ADMISSION,
    EVENT_SEMANTIC_PROPOSAL,
    ActivityLedgerService,
    file_sha256,
    safe_sha256_payload,
    safe_typed_ref,
)
from automation_studio.external_agent_collaboration import (
    ExternalAgentCollaborationRequest,
    collaborate_external_agent,
)
from automation_studio.external_agent_bounded_dialogue import (
    ExternalAgentDialogueReplyRequest,
    ExternalAgentDialogueService,
    ExternalAgentDialogueStartRequest,
)
from automation_studio.external_agent_readonly_evidence_mediation import (
    ExternalAgentEvidenceMediationRequest,
    ExternalAgentReadonlyEvidenceMediator,
)
from automation_studio.external_agent_visual_evidence_mediation import (
    ExternalAgentVisualEvidenceMediationRequest,
    ExternalAgentVisualEvidenceMediator,
)
from automation_studio.external_integration_host import BoundedExternalIntegrationHost
from automation_studio.resident_context_ring import ResidentContextService
from automation_studio.resident_visual_context import ResidentVisualContextService
from automation_studio.resident_consultation import ResidentConsultationService
from automation_studio.resident_conversational_activation import KoyoriConversationActivationService
from automation_studio.cognition_activation_ingress import CognitionActivationIngress
from automation_studio.cognition_candidate_final_admission import CognitionCandidateFinalAdmissionBridge
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.resident_cognition_observation_activation import (
    ResidentRA2BoundedObservationActivation,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryRepository,
)
from automation_studio.saved_blueprint_executable_identity import (
    capture_saved_blueprint_executable_identity,
    verify_current_saved_blueprint_executable_identity,
)
from automation_studio.learned_capability_semantic_index import (
    LearnedCapabilitySemanticIndexRepository,
)
from automation_studio.capability_eligibility_projection import (
    project_current_capability_eligibility,
)
from automation_studio.installed_skill_product import (
    MATCHED as INSTALLED_SKILL_MATCHED,
    exact_skill_goal_request,
    match_installed_skill_request,
    project_installed_skill_catalog,
)
from automation_studio.resident_foreground_context import ResidentForegroundContextService
from automation_studio.human_demonstration_recording_session import HumanDemonstrationRecordingSessionService
from automation_studio.resident_learning_orchestration import ResidentLearningOrchestrationService
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_ambient_grounding_review_bridge import ResidentAmbientGroundingReviewBridgeService
from automation_studio.resident_learning_evidence_projection import (
    ResidentLearningEvidenceProjectionOrchestrationService,
)
from automation_studio.resident_ambient_learning_evidence_consolidation import (
    ResidentAmbientLearningEvidenceConsolidationService,
)
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationService,
)
from automation_studio.resident_learned_capability_admission_installation import (
    ResidentLearnedCapabilityAdmissionInstallationService,
)
from automation_studio.resident_demonstration_realization_authoring import (
    ResidentDemonstrationRealizationAuthoringService,
)
from automation_studio.resident_ambient_realization_authoring import (
    ResidentAmbientRealizationAuthoringService,
)
from automation_studio.resident_demonstration_realization_review import (
    ResidentDemonstrationRealizationReviewService,
)
from automation_studio.deterministic_body_action_authoring import (
    DeterministicBodyActionAuthoringService,
)
from automation_studio.body_vocabulary import BodyVocabularyService
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingService
from automation_studio.action_realization import ActionRealizationError, ActionRealizationService
from automation_studio.ambient_learning_action_realization_provider import (
    AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
    AmbientLearningActionRealizationProvider,
)
from automation_studio.teaching_session import TeachingSessionService
from automation_studio.guided_teaching_visual_perception_probe import GuidedTeachingVisualPerceptionProbeService
from automation_studio.guided_teaching_failure_inspection import GuidedTeachingFailureInspectionBridgeService
from automation_studio.guided_teaching_correction_verification import GuidedTeachingCorrectionVerificationService
from automation_studio.guided_teaching_action_teaching import GuidedTeachingActionTeachingService
from automation_studio.guided_teaching_verified_learning_feedback import GuidedTeachingVerifiedLearningFeedbackService
from automation_studio.guided_teaching_verified_feedback_consumer_projection import GuidedTeachingVerifiedFeedbackConsumerProjectionService
from automation_studio.guided_teaching_verified_feedback_candidate_review import GuidedTeachingVerifiedFeedbackCandidateReviewService
from automation_studio.guided_teaching_reviewed_consumer_dispatch_hub import GuidedTeachingReviewedConsumerDispatchHubService
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_actuation_context import GuidedTeachingActuationContextBindingService
from automation_studio.guided_teaching_turn_dispatch import GuidedTeachingTurnDispatchBridgeService
from automation_studio.learning_session_provenance import (
    DEFAULT_AMBIENT_IDLE_THRESHOLD_MS,
    LEARNING_PURPOSE_PRODUCT,
    LearningSessionService,
    LearningTargetIdentity,
)
from automation_studio.resident_state_projection import project_resident_state
from automation_studio.resident_request_inbox import (
    AUTHORING_MODE_SINGLE_BEHAVIOR,
    ResidentNaturalLanguageGoalRequest,
    ResidentRequestInbox,
    ResidentRunOptions,
    ResidentRunSavedBlueprintRequest,
)

RESIDENT_LOCAL_CONTROL_SCHEMA = "resident_local_control_v0_1"
RESIDENT_LOCAL_CONTROL_CONTRACT = (
    "authenticated_loopback_typed_control_to_existing_resident_host_and_request_inbox_"
    "no_runner_no_runtimeplan_no_direct_input_no_shell_no_hidden_queue_typed_clarification_reply_bounded_higher_model_"
    "one_shot_external_agent_at_most_two_explicit_turn_dialogue_host_admitted_readonly_and_visual_evidence_"
    "mediation_and_product_owned_cognition_activation_with_bounded_observation_reactivation_explicit_semantic_"
    "composition_proposal_activation_and_explicit_candidate_final_admission_to_existing_request_inbox_activation_"
    "cc1_resolution_and_explicit_fresh_unresolved_work_resume_plus_supervised_human_demonstration_recording_"
    "and_manual_or_ambient_learning_session_mode_provenance_plus_resident_learning_orchestration_control_plus_durable_product_human_grounding_review_ingress_"
    "plus_explicit_hd10c_grounding_hd10d_review_canonical_run_evidence_observation_and_hd10e_admission_library_install_plus_dr3_product_owned_demonstration_realization_blueprint_authoring_dr4_review_and_dr5_existing_hd12b_verification_handoff_"
    "plus_pp1_practice_permission_profile_authoring_status_and_fresh_policy_evaluation_no_execution_authority_"
    "plus_ap1_bounded_supervised_autonomous_practice_session_orchestration_plus_ap2_readonly_autonomous_practice_episode_provenance_"
    "plus_lf1_readonly_source_aware_practice_learning_feedback_no_strategy_memory_or_training_dataset_mutation_no_second_runner_no_autoresume_"
    "plus_gt1_process_local_structured_teaching_session_envelope_public_facts_only_plus_gt2_reference_image_visual_probe_through_existing_resident_observation_evidence_d1_d2_and_generic_template_observer_recognition_not_equal_grounding_plus_gt3_exact_failed_frame_to_existing_training_workbench_human_correction_evidence_no_recapture_no_runtime_or_learning_promotion_authority_plus_gt4_human_correction_fresh_reobserve_verification_reusing_gt2_positive_verification_requires_grounding_plus_gt5_action_teaching_via_action_realization_intent_arbiter_normal_saved_blueprint_resident_inbox_canonical_unique_runner_structured_failure_diagnosis_no_backend_autoselection_no_learning_promotion_authority_plus_gt6_durable_verified_learning_feedback_candidate_only_downstream_review_no_truth_mutation_plus_gtp1_readonly_guided_teaching_classroom_projection_plus_gtp2_exact_projection_hash_single_turn_single_operation_admission_record_only_plus_gtp3_resident_conversation_explicit_teaching_mode_proposal_and_gtp2_admission_no_operation_dispatch_no_scheduler_no_execution_or_learning_truth_mutation_plus_gtp4_explicit_process_local_seed_outputtransport_and_current_windowtarget_actuation_context_binding_no_dispatch_no_operator_confirmation_persistence_plus_gtp5_exact_one_admitted_turn_revalidated_projection_one_existing_gt_operation_dispatch_bridge_action_context_only_from_gtp4_fresh_real_input_confirmation_no_teaching_runner_no_autofollowup_plus_gtl1_readonly_verified_feedback_consumer_projection_plus_gtl2_durable_exact_candidate_approve_reject_defer_review_fact_no_consumer_dispatch_or_downstream_truth_mutation_plus_gtl3_exact_approved_training_correction_candidate_to_source_neutral_training_workbench_pending_hard_sample_review_ingress_plus_gtl4_exact_approved_visual_exemplar_candidate_to_source_neutral_pending_visual_exemplar_resource_review_ingress_via_single_route_dispatch_hub_no_auto_promotion_plus_a04_typed_authoritative_visual_subscribe_snapshot_unsubscribe_metadata_only_control_no_pixel_payload_plus_oc6_library_first_installed_skill_preview_and_explicit_reuse_through_existing_sa1_sa2_sc4_resident_inbox_no_second_registry_planner_runner_or_direct_input_v0_41"
)
RESIDENT_LOCAL_CONTROL_ENDPOINT_SCHEMA = "resident_local_control_endpoint_v0_1"
RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA = "resident_local_control_request_v0_1"
RESIDENT_LOCAL_CONTROL_RESPONSE_SCHEMA = "resident_local_control_response_v0_1"
RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME = "koyori_resident_control.json"

CONTROL_HEALTH = "health"
CONTROL_BODY_PROPRIOCEPTION = "body_proprioception"
CONTROL_DEVICE_HEALTH_ADMISSION = "device_health_admission"
CONTROL_BACKGROUND_WORK_DIAGNOSTICS = "background_work_diagnostics"
CONTROL_STATE_PROJECTION = "state_projection"
CONTROL_ACTIVITY_LEDGER_STATUS = "activity_ledger_status"
CONTROL_ACTIVITY_LEDGER_RECENT = "activity_ledger_recent"
CONTROL_ACTIVITY_LEDGER_QUERY = "activity_ledger_query"
CONTROL_PRACTICE_PERMISSION_STATUS = "practice_permission_status"
CONTROL_PRACTICE_PERMISSION_PROFILES = "practice_permission_profiles"
CONTROL_PRACTICE_PERMISSION_UPSERT = "practice_permission_upsert"
CONTROL_PRACTICE_PERMISSION_SET_ENABLED = "practice_permission_set_enabled"
CONTROL_PRACTICE_PERMISSION_EVALUATE = "practice_permission_evaluate"
CONTROL_PRACTICE_SESSION_STATUS = "practice_session_status"
CONTROL_PRACTICE_TASK_AGENDA_START = "practice_task_agenda_start"
CONTROL_PRACTICE_TASK_AGENDA_STATUS = "practice_task_agenda_status"
CONTROL_PRACTICE_TASK_AGENDA_STOP = "practice_task_agenda_stop"
CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER = "practice_task_agenda_takeover"
CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP = "practice_task_agenda_emergency_stop"
CONTROL_PRACTICE_TASK_AGENDA_CONFIRM = "practice_task_agenda_confirm"
CONTROL_PRACTICE_SESSION_START = "practice_session_start"
CONTROL_PRACTICE_SESSION_PAUSE = "practice_session_pause"
CONTROL_PRACTICE_SESSION_RESUME = "practice_session_resume"
CONTROL_PRACTICE_SESSION_TAKEOVER = "practice_session_takeover"
CONTROL_PRACTICE_SESSION_CANCEL = "practice_session_cancel"
CONTROL_PRACTICE_SESSION_EMERGENCY_STOP = "practice_session_emergency_stop"
CONTROL_PRACTICE_EPISODE_STATUS = "practice_episode_status"
CONTROL_PRACTICE_EPISODE_RECENT = "practice_episode_recent"
CONTROL_PRACTICE_EPISODE_QUERY = "practice_episode_query"
CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS = "practice_learning_feedback_status"
CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT = "practice_learning_feedback_snapshot"
CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY = "practice_learning_feedback_query"
CONTROL_SUBMIT_SAVED_BLUEPRINT = "submit_saved_blueprint"
CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL = "submit_natural_language_goal"
CONTROL_REQUEST_SNAPSHOT = "request_snapshot"
CONTROL_RECENT_REQUESTS = "recent_requests"
CONTROL_PENDING_CLARIFICATIONS = "pending_clarifications"
CONTROL_REPLY_CLARIFICATION = "reply_clarification"
CONTROL_PENDING_RESOLUTION_ESCALATIONS = "pending_resolution_escalations"
CONTROL_RUN_SNAPSHOT = "run_snapshot"
CONTROL_COMPLETED_RUN_SUMMARIES = "completed_run_summaries"
CONTROL_RUN_COMMAND = "run_command"
CONTROL_ENVIRONMENT_SNAPSHOT = "environment_snapshot"
CONTROL_OBSERVE_ONCE = "observe_once"
CONTROL_OBSERVE_FRESH_ONCE = "observe_fresh_once"
CONTROL_OBSERVE_ONCE_WITH_VISUAL = "observe_once_with_visual"
CONTROL_CONFIGURE_OBSERVATION = "configure_observation"
CONTROL_WINDOW_TARGET_SNAPSHOT = "window_target_snapshot"
CONTROL_WINDOW_TARGET_PROFILES = "window_target_profiles"
CONTROL_WINDOW_TARGET_BIND_SELECTED = "window_target_bind_selected"
CONTROL_WINDOW_TARGET_BIND_PROFILE = "window_target_bind_profile"
CONTROL_WINDOW_TARGET_RERESOLVE = "window_target_reresolve"
CONTROL_WINDOW_TARGET_UNBIND = "window_target_unbind"
CONTROL_WINDOW_TARGET_RESOLVE_LEASE = "window_target_resolve_lease"
CONTROL_WINDOW_TARGET_VALIDATE_LEASE = "window_target_validate_lease"
CONTROL_CONTEXT_CURRENT = "context_current"
CONTROL_CONTEXT_RECENT = "context_recent"
CONTROL_ATTENTION_BEGIN = "attention_begin"
CONTROL_ATTENTION_END = "attention_end"
CONTROL_VISUAL_CURRENT = "visual_current"
CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE = "authoritative_visual_subscribe"
CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT = "authoritative_visual_snapshot"
CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT = "authoritative_visual_overlay_snapshot"
CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT = "authoritative_visual_demand_snapshot"
CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE = "authoritative_visual_perception_pause"
CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME = "authoritative_visual_perception_resume"
CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE = "authoritative_visual_unsubscribe"
CONTROL_CONSULTATION_CONTEXT = "consultation_context"
CONTROL_CONSULT = "consult"
CONTROL_CONSULTATION_HEALTH = "consultation_health"
CONTROL_CONSULTATION_MODEL_CATALOG = "consultation_model_catalog"
CONTROL_CONSULTATION_CANCEL = "consultation_cancel"
CONTROL_KOYORI_CHAT = "koyori_chat"
CONTROL_KOYORI_CHAT_HEALTH = "koyori_chat_health"
CONTROL_KOYORI_CHAT_CANCEL = "koyori_chat_cancel"
CONTROL_KOYORI_CHAT_MODEL_CATALOG = "koyori_chat_model_catalog"
CONTROL_KOYORI_CHAT_MODEL_SELECT = "koyori_chat_model_select"
CONTROL_KOYORI_CHAT_RESIDENT_MODELS = "koyori_chat_resident_models"
CONTROL_KOYORI_CHAT_RELEASE_MODEL = "koyori_chat_release_model"
CONTROL_KOYORI_CHAT_SESSION_OPEN = "koyori_chat_session_open"
CONTROL_KOYORI_CHAT_SESSION_RESET = "koyori_chat_session_reset"
CONTROL_KOYORI_CHAT_SESSION_HISTORY = "koyori_chat_session_history"
CONTROL_KOYORI_CHAT_SESSION_DECIDE = "koyori_chat_session_decide"
CONTROL_KOYORI_CHAT_OBSERVE = "koyori_chat_observe"
CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT = "resident_brain_interaction_snapshot"
CONTROL_RESIDENT_BRAIN_PROPOSAL = "resident_brain_proposal"
CONTROL_RESIDENT_BRAIN_USER_REPLY = "resident_brain_user_reply"
CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW = "resident_brain_memory_review"
CONTROL_TEACHING_SESSION_STATUS = "teaching_session_status"
CONTROL_TEACHING_SESSION_SNAPSHOT = "teaching_session_snapshot"
CONTROL_TEACHING_SESSION_START = "teaching_session_start"
CONTROL_TEACHING_SESSION_TRANSITION = "teaching_session_transition"
CONTROL_TEACHING_SESSION_APPEND_EVIDENCE = "teaching_session_append_evidence"
CONTROL_TEACHING_SESSION_RECORD_ATTEMPT = "teaching_session_record_attempt"
CONTROL_TEACHING_SESSION_RECORD_DIAGNOSIS = "teaching_session_record_diagnosis"
CONTROL_TEACHING_SESSION_RECORD_CORRECTION = "teaching_session_record_correction"
CONTROL_TEACHING_SESSION_RECORD_VERIFICATION = "teaching_session_record_verification"
CONTROL_TEACHING_SESSION_CANCEL = "teaching_session_cancel"
CONTROL_TEACHING_SESSION_FINALIZE = "teaching_session_finalize"
CONTROL_TEACHING_VISUAL_PROBE = "teaching_visual_probe"
CONTROL_TEACHING_FAILURE_INSPECTION_STATUS = "teaching_failure_inspection_status"
CONTROL_TEACHING_FAILURE_INSPECTION_PREPARE = "teaching_failure_inspection_prepare"
CONTROL_TEACHING_FAILURE_INSPECTION_SNAPSHOT = "teaching_failure_inspection_snapshot"
CONTROL_TEACHING_FAILURE_CORRECTION_COMMIT = "teaching_failure_correction_commit"
CONTROL_TEACHING_CORRECTION_VERIFICATION_STATUS = "teaching_correction_verification_status"
CONTROL_TEACHING_CORRECTION_VERIFY = "teaching_correction_verify"
CONTROL_TEACHING_ACTION_STATUS = "teaching_action_status"
CONTROL_TEACHING_ACTION_ATTEMPT = "teaching_action_attempt"
CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS = "teaching_learning_feedback_status"
CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT = "teaching_learning_feedback_recent"
CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT = "teaching_learning_feedback_commit"
CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION_STATUS = "teaching_feedback_consumer_projection_status"
CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION = "teaching_feedback_consumer_projection"
CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATUS = "teaching_feedback_candidate_review_status"
CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SNAPSHOT = "teaching_feedback_candidate_review_snapshot"
CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SUBMIT = "teaching_feedback_candidate_review_submit"
CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_STATUS = "teaching_feedback_consumer_dispatch_status"
CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_SNAPSHOT = "teaching_feedback_consumer_dispatch_snapshot"
CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH = "teaching_feedback_consumer_dispatch"
CONTROL_TEACHING_CLASSROOM_PROJECTION = "teaching_classroom_projection"
CONTROL_TEACHING_TURN_STATUS = "teaching_turn_status"
CONTROL_TEACHING_TURN_SNAPSHOT = "teaching_turn_snapshot"
CONTROL_TEACHING_TURN_ADMIT = "teaching_turn_admit"
CONTROL_TEACHING_CONVERSATION_STATUS = "teaching_conversation_status"
CONTROL_TEACHING_CONVERSATION_PREVIEW = "teaching_conversation_preview"
CONTROL_TEACHING_CONVERSATION_TURN = "teaching_conversation_turn"
CONTROL_TEACHING_CONVERSATION_CANCEL = "teaching_conversation_cancel"
CONTROL_TEACHING_ACTUATION_CONTEXT_STATUS = "teaching_actuation_context_status"
CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT = "teaching_actuation_context_snapshot"
CONTROL_TEACHING_ACTUATION_CONTEXT_BIND = "teaching_actuation_context_bind"
CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR = "teaching_actuation_context_clear"
CONTROL_TEACHING_TURN_DISPATCH_STATUS = "teaching_turn_dispatch_status"
CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT = "teaching_turn_dispatch_snapshot"
CONTROL_TEACHING_TURN_DISPATCH = "teaching_turn_dispatch"
CONTROL_COGNITION_AMBIGUITY = "cognition_ambiguity"
CONTROL_COGNITION_CANDIDATE_ADMIT = "cognition_candidate_admit"
CONTROL_COGNITION_CANDIDATE_ACTIVATE = "cognition_candidate_activate"
CONTROL_COGNITION_SEMANTIC_COMPOSITION = "cognition_semantic_composition"
CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT = "cognition_semantic_composition_admit"
CONTROL_COGNITION_BELIEF_EVALUATE = "cognition_belief_evaluate"
CONTROL_UNRESOLVED_WORK_CURRENT = "unresolved_work_current"
CONTROL_TASK_CONTINUITY = "task_continuity"
CONTROL_UNRESOLVED_WORK_PREPARE = "unresolved_work_prepare"
CONTROL_UNRESOLVED_WORK_RESUME = "unresolved_work_resume"
CONTROL_EXTERNAL_AGENT_HANDOFF = "external_agent_handoff"
CONTROL_EXTERNAL_AGENT_DIALOGUE_START = "external_agent_dialogue_start"
CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY = "external_agent_dialogue_reply"
CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_EVIDENCE = "external_agent_dialogue_reply_with_evidence"
CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_VISUAL_EVIDENCE = "external_agent_dialogue_reply_with_visual_evidence"
CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES = "pending_external_agent_dialogues"
CONTROL_FOREGROUND_CONTEXT = "foreground_context"
CONTROL_HUMAN_DEMONSTRATION_BEGIN = "human_demonstration_begin"
CONTROL_HUMAN_DEMONSTRATION_STATUS = "human_demonstration_status"
CONTROL_HUMAN_DEMONSTRATION_END = "human_demonstration_end"
CONTROL_HUMAN_DEMONSTRATION_ABORT = "human_demonstration_abort"
CONTROL_LEARNING_MANUAL_BEGIN = "learning_manual_begin"
CONTROL_LEARNING_AMBIENT_BEGIN = "learning_ambient_begin"
CONTROL_LEARNING_STATUS = "learning_status"
CONTROL_LEARNING_STOP = "learning_stop"
CONTROL_LEARNING_PROJECTION_STATUS = "learning_projection_status"
CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS = "learning_ambient_consolidation_status"
CONTROL_GROUNDING_REVIEW_STATUS = "grounding_review_status"
CONTROL_GROUNDING_REVIEW_PENDING = "grounding_review_pending"
CONTROL_GROUNDING_REVIEW_SUBMIT = "grounding_review_submit"
CONTROL_GROUNDING_REVIEW_RECEIPT = "grounding_review_receipt"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS = "learned_capability_candidate_status"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING = "learned_capability_candidate_pending_grounding"
CONTROL_AMBIENT_REALIZATION_CANDIDATES = "ambient_realization_candidates"
CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT = "ambient_realization_author_draft"
CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR = "deterministic_body_action_author"
CONTROL_BODY_VOCABULARY_CATALOG = "body_vocabulary_catalog"
CONTROL_BODY_VOCABULARY_IMPORT = "body_vocabulary_import"
CONTROL_BODY_VOCABULARY_REMOVE = "body_vocabulary_remove"
CONTROL_BODY_VOCABULARY_RESOLVE = "body_vocabulary_resolve"
CONTROL_GAMEPLAY_IO_CATALOG = "gameplay_io_catalog"
CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION = "gameplay_io_author_observation"
CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION = "gameplay_io_author_temporal_observation"
CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION = "gameplay_io_author_meter_observation"
CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION = "gameplay_io_author_patch_template_observation"
CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET = "gameplay_io_author_dynamic_scene_entity_target"
CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION = "gameplay_io_inspect_observation"
CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST = "gameplay_io_author_output_test"
CONTROL_GAMEPLAY_SKILL_BINDING_STATUS = "gameplay_skill_binding_status"
CONTROL_GAMEPLAY_SKILL_CANDIDATES = "gameplay_skill_candidates"
CONTROL_GAMEPLAY_SKILL_VERIFY = "gameplay_skill_verify"
CONTROL_GAMEPLAY_SKILL_APPROVE = "gameplay_skill_approve"
CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW = "gameplay_target_skill_preview"
CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE = "gameplay_target_skill_invoke"
CONTROL_GAMEPLAY_TARGET_SKILL_STATUS = "gameplay_target_skill_status"
CONTROL_GAMEPLAY_TARGET_SKILL_CANCEL = "gameplay_target_skill_cancel"
CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT = "learned_skill_library_snapshot"
CONTROL_LEARNED_SKILL_LIBRARY_REVOKE = "learned_skill_library_revoke"
AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT = (
    "typed_resident_readonly_projection_of_explicitly_grounded_pure_ambient_gr2_semantic_recurrence_"
    "through_source_neutral_action_realization_candidate_seam_unresolved_primitive_no_input_inference_"
    "no_blueprint_runtimeplan_runner_registry_admission_capture_or_input_authority_v0_1"
)
CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT = "demonstration_realization_author_draft"
CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS = "demonstration_realization_review_status"
CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING = "demonstration_realization_review_pending"
CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT = "demonstration_realization_review_submit"
CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM = "demonstration_realization_verification_arm"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT = "learned_capability_candidate_grounding_submit"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET = "learned_capability_candidate_authoring_reset"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT = "learned_capability_candidate_review_submit"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM = "learned_capability_candidate_verification_arm"
CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM = "learned_capability_candidate_verification_disarm"
CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS = "learned_capability_admission_status"
CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION = "learned_capability_pending_admission"
CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT = "learned_capability_admission_submit"
CONTROL_LEARNED_CAPABILITY_CATALOG = "learned_capability_catalog"
CONTROL_INSTALLED_SKILL_PREVIEW = "installed_skill_preview"
CONTROL_INSTALLED_SKILL_INVOKE = "installed_skill_invoke"
CONTROL_REGISTER_AUX_SURFACE = "register_aux_surface"
CONTROL_UNREGISTER_AUX_SURFACE = "unregister_aux_surface"
CONTROL_SHUTDOWN = "shutdown"
CONTROL_CAPABILITIES = "capabilities"
CONTROL_AUTHORING_SEARCH = "authoring_search"
CONTROL_BLUEPRINT_PREFLIGHT = "blueprint_preflight"
CONTROL_GOAL_PROVIDER_STATUS = "goal_provider_status"
CONTROL_HEALTH_SUMMARY = "health_summary"
CONTROL_WINDOW_TARGET_CANDIDATES = "window_target_candidates"
CONTROL_AUTHORED_SKILL_PROPOSE = "authored_skill_propose"
CONTROL_AUTHORED_SKILL_CANDIDATE = "authored_skill_candidate"
CONTROL_AUTHORED_SKILL_APPROVE = "authored_skill_approve"
CONTROL_TEMPORAL_WAKE_STATUS = "temporal_wake_status"
CONTROL_TEMPORAL_WAKE_SCHEDULE = "temporal_wake_schedule"
CONTROL_TEMPORAL_WAKE_CANCEL = "temporal_wake_cancel"
CONTROL_TEMPORAL_WAKE_REASSESS = "temporal_wake_reassess"
CONTROL_SAFETY_STATUS = "safety_status"
CONTROL_RECOVER_SAFETY_QUARANTINE = "recover_safety_quarantine"
RESIDENT_LOCAL_CONTROL_OPERATIONS = {
    CONTROL_SAFETY_STATUS, CONTROL_RECOVER_SAFETY_QUARANTINE,
    CONTROL_TEMPORAL_WAKE_STATUS, CONTROL_TEMPORAL_WAKE_SCHEDULE,
    CONTROL_TEMPORAL_WAKE_CANCEL, CONTROL_TEMPORAL_WAKE_REASSESS,
    CONTROL_AUTHORED_SKILL_PROPOSE,
    CONTROL_AUTHORED_SKILL_CANDIDATE,
    CONTROL_AUTHORED_SKILL_APPROVE,
    CONTROL_GOAL_PROVIDER_STATUS,
    CONTROL_HEALTH_SUMMARY,
    CONTROL_WINDOW_TARGET_CANDIDATES,
    CONTROL_CAPABILITIES,
    CONTROL_AUTHORING_SEARCH,
    CONTROL_BLUEPRINT_PREFLIGHT,
    CONTROL_DEVICE_HEALTH_ADMISSION,
    CONTROL_BODY_PROPRIOCEPTION,
    CONTROL_BACKGROUND_WORK_DIAGNOSTICS,
    CONTROL_HEALTH,
    CONTROL_STATE_PROJECTION,
    CONTROL_ACTIVITY_LEDGER_STATUS,
    CONTROL_ACTIVITY_LEDGER_RECENT,
    CONTROL_ACTIVITY_LEDGER_QUERY,
    CONTROL_PRACTICE_PERMISSION_STATUS,
    CONTROL_PRACTICE_PERMISSION_PROFILES,
    CONTROL_PRACTICE_PERMISSION_UPSERT,
    CONTROL_PRACTICE_PERMISSION_SET_ENABLED,
    CONTROL_PRACTICE_PERMISSION_EVALUATE,
    CONTROL_PRACTICE_SESSION_STATUS,
    CONTROL_PRACTICE_TASK_AGENDA_START,
    CONTROL_PRACTICE_TASK_AGENDA_STATUS,
    CONTROL_PRACTICE_TASK_AGENDA_STOP,
    CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER,
    CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP,
    CONTROL_PRACTICE_TASK_AGENDA_CONFIRM,
    CONTROL_PRACTICE_SESSION_START,
    CONTROL_PRACTICE_SESSION_PAUSE,
    CONTROL_PRACTICE_SESSION_RESUME,
    CONTROL_PRACTICE_SESSION_TAKEOVER,
    CONTROL_PRACTICE_SESSION_CANCEL,
    CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
    CONTROL_PRACTICE_EPISODE_STATUS,
    CONTROL_PRACTICE_EPISODE_RECENT,
    CONTROL_PRACTICE_EPISODE_QUERY,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_RECENT_REQUESTS,
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_REPLY_CLARIFICATION,
    CONTROL_PENDING_RESOLUTION_ESCALATIONS,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_COMPLETED_RUN_SUMMARIES,
    CONTROL_RUN_COMMAND,
    CONTROL_ENVIRONMENT_SNAPSHOT,
    CONTROL_OBSERVE_ONCE,
    CONTROL_OBSERVE_FRESH_ONCE,
    CONTROL_OBSERVE_ONCE_WITH_VISUAL,
    CONTROL_CONFIGURE_OBSERVATION,
    CONTROL_WINDOW_TARGET_SNAPSHOT,
    CONTROL_WINDOW_TARGET_PROFILES,
    CONTROL_WINDOW_TARGET_BIND_SELECTED,
    CONTROL_WINDOW_TARGET_BIND_PROFILE,
    CONTROL_WINDOW_TARGET_RERESOLVE,
    CONTROL_WINDOW_TARGET_UNBIND,
    CONTROL_WINDOW_TARGET_RESOLVE_LEASE,
    CONTROL_WINDOW_TARGET_VALIDATE_LEASE,
    CONTROL_CONTEXT_CURRENT,
    CONTROL_CONTEXT_RECENT,
    CONTROL_ATTENTION_BEGIN,
    CONTROL_ATTENTION_END,
    CONTROL_VISUAL_CURRENT,
    CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE,
    CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE,
    CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME,
    CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE,
    CONTROL_CONSULTATION_CONTEXT,
    CONTROL_CONSULT,
    CONTROL_CONSULTATION_HEALTH,
    CONTROL_CONSULTATION_MODEL_CATALOG,
    CONTROL_CONSULTATION_CANCEL,
    CONTROL_KOYORI_CHAT,
    CONTROL_KOYORI_CHAT_HEALTH,
    CONTROL_KOYORI_CHAT_CANCEL,
    CONTROL_KOYORI_CHAT_MODEL_CATALOG,
    CONTROL_KOYORI_CHAT_MODEL_SELECT,
    CONTROL_KOYORI_CHAT_RESIDENT_MODELS,
    CONTROL_KOYORI_CHAT_RELEASE_MODEL,
    CONTROL_KOYORI_CHAT_SESSION_OPEN,
    CONTROL_KOYORI_CHAT_SESSION_RESET,
    CONTROL_KOYORI_CHAT_SESSION_HISTORY,
    CONTROL_KOYORI_CHAT_SESSION_DECIDE,
    CONTROL_KOYORI_CHAT_OBSERVE,
    CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT,
    CONTROL_RESIDENT_BRAIN_USER_REPLY,
    CONTROL_RESIDENT_BRAIN_PROPOSAL,
    CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW,
    CONTROL_TEACHING_SESSION_STATUS,
    CONTROL_TEACHING_SESSION_SNAPSHOT,
    CONTROL_TEACHING_SESSION_START,
    CONTROL_TEACHING_SESSION_TRANSITION,
    CONTROL_TEACHING_SESSION_APPEND_EVIDENCE,
    CONTROL_TEACHING_SESSION_RECORD_ATTEMPT,
    CONTROL_TEACHING_SESSION_RECORD_DIAGNOSIS,
    CONTROL_TEACHING_SESSION_RECORD_CORRECTION,
    CONTROL_TEACHING_SESSION_RECORD_VERIFICATION,
    CONTROL_TEACHING_SESSION_CANCEL,
    CONTROL_TEACHING_SESSION_FINALIZE,
    CONTROL_TEACHING_VISUAL_PROBE,
    CONTROL_TEACHING_FAILURE_INSPECTION_STATUS,
    CONTROL_TEACHING_FAILURE_INSPECTION_PREPARE,
    CONTROL_TEACHING_FAILURE_INSPECTION_SNAPSHOT,
    CONTROL_TEACHING_FAILURE_CORRECTION_COMMIT,
    CONTROL_TEACHING_CORRECTION_VERIFICATION_STATUS,
    CONTROL_TEACHING_CORRECTION_VERIFY,
    CONTROL_TEACHING_ACTION_STATUS,
    CONTROL_TEACHING_ACTION_ATTEMPT,
    CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS,
    CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT,
    CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION_STATUS,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATUS,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SNAPSHOT,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_STATUS,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_SNAPSHOT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH,
    CONTROL_TEACHING_CLASSROOM_PROJECTION,
    CONTROL_TEACHING_TURN_STATUS,
    CONTROL_TEACHING_TURN_SNAPSHOT,
    CONTROL_TEACHING_TURN_ADMIT,
    CONTROL_TEACHING_CONVERSATION_STATUS,
    CONTROL_TEACHING_CONVERSATION_PREVIEW,
    CONTROL_TEACHING_CONVERSATION_TURN,
    CONTROL_TEACHING_CONVERSATION_CANCEL,
    CONTROL_TEACHING_ACTUATION_CONTEXT_STATUS,
    CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT,
    CONTROL_TEACHING_ACTUATION_CONTEXT_BIND,
    CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR,
    CONTROL_TEACHING_TURN_DISPATCH_STATUS,
    CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT,
    CONTROL_TEACHING_TURN_DISPATCH,
    CONTROL_COGNITION_AMBIGUITY,
    CONTROL_COGNITION_CANDIDATE_ADMIT,
    CONTROL_COGNITION_CANDIDATE_ACTIVATE,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
    CONTROL_COGNITION_BELIEF_EVALUATE,
    CONTROL_UNRESOLVED_WORK_CURRENT,
    CONTROL_UNRESOLVED_WORK_PREPARE,
    CONTROL_UNRESOLVED_WORK_RESUME,
    CONTROL_TASK_CONTINUITY,
    CONTROL_EXTERNAL_AGENT_HANDOFF,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_START,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_EVIDENCE,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_VISUAL_EVIDENCE,
    CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES,
    CONTROL_FOREGROUND_CONTEXT,
    CONTROL_HUMAN_DEMONSTRATION_BEGIN,
    CONTROL_HUMAN_DEMONSTRATION_STATUS,
    CONTROL_HUMAN_DEMONSTRATION_END,
    CONTROL_HUMAN_DEMONSTRATION_ABORT,
    CONTROL_LEARNING_MANUAL_BEGIN,
    CONTROL_LEARNING_AMBIENT_BEGIN,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_STOP,
    CONTROL_LEARNING_PROJECTION_STATUS,
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    CONTROL_GROUNDING_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_SUBMIT,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR,
    CONTROL_BODY_VOCABULARY_CATALOG,
    CONTROL_BODY_VOCABULARY_IMPORT,
    CONTROL_BODY_VOCABULARY_REMOVE,
    CONTROL_BODY_VOCABULARY_RESOLVE,
    CONTROL_GAMEPLAY_IO_CATALOG,
    CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
    CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
    CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
    CONTROL_GAMEPLAY_SKILL_CANDIDATES,
    CONTROL_GAMEPLAY_SKILL_VERIFY,
    CONTROL_GAMEPLAY_SKILL_APPROVE,
    CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW,
    CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE,
    CONTROL_GAMEPLAY_TARGET_SKILL_STATUS,
    CONTROL_GAMEPLAY_TARGET_SKILL_CANCEL,
    CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT,
    CONTROL_LEARNED_SKILL_LIBRARY_REVOKE,
    CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CATALOG,
    CONTROL_INSTALLED_SKILL_PREVIEW,
    CONTROL_INSTALLED_SKILL_INVOKE,
    CONTROL_REGISTER_AUX_SURFACE,
    CONTROL_UNREGISTER_AUX_SURFACE,
    CONTROL_SHUTDOWN,
}

RUN_COMMANDS = {COMMAND_PAUSE, COMMAND_RESUME, COMMAND_STOP, COMMAND_CANCEL}

CONTROL_OK = "CONTROL_OK"
CONTROL_INVALID_REQUEST = "CONTROL_INVALID_REQUEST"
CONTROL_AUTH_FAILED = "CONTROL_AUTH_FAILED"
CONTROL_UNKNOWN_OPERATION = "CONTROL_UNKNOWN_OPERATION"
CONTROL_INVALID_PAYLOAD = "CONTROL_INVALID_PAYLOAD"
CONTROL_INTERNAL_ERROR = "CONTROL_INTERNAL_ERROR"
CONTROL_ENDPOINT_UNAVAILABLE = "CONTROL_ENDPOINT_UNAVAILABLE"
CONTROL_RESPONSE_TOO_LARGE = "CONTROL_RESPONSE_TOO_LARGE"
CONTROL_REQUEST_TOO_LARGE = "CONTROL_REQUEST_TOO_LARGE"
CONTROL_MUTATION_REJECTED_STOPPING = "CONTROL_MUTATION_REJECTED_STOPPING"

DEFAULT_MAX_MESSAGE_BYTES = 1_048_576
DEFAULT_CLIENT_TIMEOUT_S = 5.0
DEFAULT_MAX_CLIENT_HANDLERS = 32

# During Resident shutdown, keep a deliberately small read-only surface alive
# while all mutation-producing control requests are refused and previously
# admitted mutations are drained.  Everything not listed here is treated as a
# mutation/resource-owning operation and therefore participates in the drain.
RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS = {
    CONTROL_SAFETY_STATUS,
    CONTROL_TEMPORAL_WAKE_STATUS,
    CONTROL_AUTHORED_SKILL_CANDIDATE,
    CONTROL_GOAL_PROVIDER_STATUS,
    CONTROL_HEALTH_SUMMARY,
    CONTROL_WINDOW_TARGET_CANDIDATES,
    CONTROL_CAPABILITIES,
    CONTROL_AUTHORING_SEARCH,
    CONTROL_BLUEPRINT_PREFLIGHT,
    CONTROL_KOYORI_CHAT_SESSION_HISTORY,
    CONTROL_DEVICE_HEALTH_ADMISSION,
    CONTROL_BODY_PROPRIOCEPTION,
    CONTROL_BACKGROUND_WORK_DIAGNOSTICS,
    CONTROL_HEALTH,
    CONTROL_STATE_PROJECTION,
    CONTROL_ACTIVITY_LEDGER_STATUS,
    CONTROL_ACTIVITY_LEDGER_RECENT,
    CONTROL_ACTIVITY_LEDGER_QUERY,
    CONTROL_PRACTICE_PERMISSION_STATUS,
    CONTROL_PRACTICE_PERMISSION_PROFILES,
    CONTROL_PRACTICE_SESSION_STATUS,
    CONTROL_PRACTICE_TASK_AGENDA_STATUS,
    CONTROL_PRACTICE_EPISODE_STATUS,
    CONTROL_PRACTICE_EPISODE_RECENT,
    CONTROL_PRACTICE_EPISODE_QUERY,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    CONTROL_COGNITION_BELIEF_EVALUATE,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_RECENT_REQUESTS,
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_PENDING_RESOLUTION_ESCALATIONS,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_COMPLETED_RUN_SUMMARIES,
    CONTROL_ENVIRONMENT_SNAPSHOT,
    CONTROL_WINDOW_TARGET_SNAPSHOT,
    CONTROL_WINDOW_TARGET_PROFILES,
    CONTROL_WINDOW_TARGET_VALIDATE_LEASE,
    CONTROL_CONTEXT_CURRENT,
    CONTROL_CONTEXT_RECENT,
    CONTROL_VISUAL_CURRENT,
    CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT,
    CONTROL_CONSULTATION_CONTEXT,
    CONTROL_CONSULTATION_HEALTH,
    CONTROL_CONSULTATION_MODEL_CATALOG,
    CONTROL_KOYORI_CHAT_HEALTH,
    CONTROL_KOYORI_CHAT_MODEL_CATALOG,
    CONTROL_KOYORI_CHAT_RESIDENT_MODELS,
    CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT,
    CONTROL_TEACHING_SESSION_STATUS,
    CONTROL_TEACHING_SESSION_SNAPSHOT,
    CONTROL_TEACHING_FAILURE_INSPECTION_STATUS,
    CONTROL_TEACHING_FAILURE_INSPECTION_SNAPSHOT,
    CONTROL_TEACHING_CORRECTION_VERIFICATION_STATUS,
    CONTROL_TEACHING_ACTION_STATUS,
    CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS,
    CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION_STATUS,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATUS,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SNAPSHOT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_STATUS,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_SNAPSHOT,
    CONTROL_TEACHING_CLASSROOM_PROJECTION,
    CONTROL_TEACHING_TURN_STATUS,
    CONTROL_TEACHING_TURN_SNAPSHOT,
    CONTROL_TEACHING_CONVERSATION_STATUS,
    CONTROL_TEACHING_CONVERSATION_PREVIEW,
    CONTROL_TEACHING_ACTUATION_CONTEXT_STATUS,
    CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT,
    CONTROL_TEACHING_TURN_DISPATCH_STATUS,
    CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT,
    CONTROL_UNRESOLVED_WORK_CURRENT,
    CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES,
    CONTROL_TASK_CONTINUITY,
    CONTROL_FOREGROUND_CONTEXT,
    CONTROL_HUMAN_DEMONSTRATION_STATUS,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_PROJECTION_STATUS,
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    CONTROL_GROUNDING_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNED_CAPABILITY_CATALOG,
    CONTROL_INSTALLED_SKILL_PREVIEW,
    CONTROL_BODY_VOCABULARY_CATALOG,
    CONTROL_BODY_VOCABULARY_RESOLVE,
    CONTROL_GAMEPLAY_IO_CATALOG,
    CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION,
    CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
    CONTROL_GAMEPLAY_SKILL_CANDIDATES,
    CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT,
    CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW,
    CONTROL_GAMEPLAY_TARGET_SKILL_STATUS,
}

StopRequest = Callable[[str], None]
NowMs = Callable[[], int]


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    text = json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temp.write_text(text, encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _read_json_mapping(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return dict(payload) if isinstance(payload, Mapping) else None


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return _jsonable(to_dict())
    if isinstance(value, Path):
        return str(value)
    return repr(value)


def _activity_safe_hash(value: Any) -> str:
    try:
        normalized = _jsonable(value)
    except Exception:
        normalized = value
    return safe_sha256_payload(normalized)


def _activity_safe_ref(kind: str, value: Any) -> str:
    return safe_typed_ref(kind, value)


def _strict_keys(payload: Mapping[str, Any], *, allowed: set[str], required: set[str] = set()) -> None:
    keys = {str(key) for key in payload}
    extra = keys - allowed
    missing = required - keys
    if extra:
        raise ValueError(f"unexpected fields: {sorted(extra)}")
    if missing:
        raise ValueError(f"missing fields: {sorted(missing)}")


def _as_mapping(value: Any, *, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return dict(value)


def _run_options(payload: Any) -> ResidentRunOptions:
    if payload is None:
        return ResidentRunOptions(source_surface="resident_local_control")
    data = _as_mapping(payload, name="run")
    allowed = {
        "max_steps",
        "run_timeout_ms",
        "self_check",
        "skip_wait",
        "execution_mode",
        "operator_confirmed_real_input",
        "operator_confirmed_target_preparation",
        "emergency_stop_armed",
        "human_takeover_priority",
        "requested_run_id",
        "source_surface",
        "event_retention",
        "task_id", "goal_ref", "goal_revision",
    }
    _strict_keys(data, allowed=allowed)
    kwargs: dict[str, Any] = {}
    for key in ("max_steps", "run_timeout_ms"):
        if key in data and data[key] is not None:
            kwargs[key] = int(data[key])
    for key in (
        "self_check",
        "skip_wait",
        "operator_confirmed_real_input",
        "operator_confirmed_target_preparation",
        "emergency_stop_armed",
        "human_takeover_priority",
    ):
        if key in data:
            if not isinstance(data[key], bool):
                raise ValueError(f"{key} must be boolean")
            kwargs[key] = bool(data[key])
    for key in ("execution_mode", "requested_run_id", "source_surface", "task_id", "goal_ref", "goal_revision"):
        if key in data:
            kwargs[key] = str(data[key] or "")
    if "event_retention" in data:
        kwargs["event_retention"] = int(data["event_retention"])
    kwargs.setdefault("source_surface", "resident_local_control")
    return ResidentRunOptions(**kwargs)


@dataclass(frozen=True)
class ResidentLocalControlEndpoint:
    host: str
    port: int
    token: str
    process_id: int
    started_at_ms: int
    state_dir: str
    schema: str = RESIDENT_LOCAL_CONTROL_ENDPOINT_SCHEMA
    contract: str = RESIDENT_LOCAL_CONTROL_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "transport": "tcp_loopback",
            "host": str(self.host),
            "port": int(self.port),
            "token": str(self.token),
            "process_id": int(self.process_id),
            "started_at_ms": int(self.started_at_ms),
            "state_dir": str(self.state_dir),
            "loopback_only": True,
            "token_required": True,
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "runtime_plan_generation_authority": False,
            "shell_authority": False,
        }


@dataclass(frozen=True)
class ResidentLocalControlResponse:
    request_id: str
    operation: str
    ok: bool
    reason: str
    result: Mapping[str, Any]
    schema: str = RESIDENT_LOCAL_CONTROL_RESPONSE_SCHEMA
    contract: str = RESIDENT_LOCAL_CONTROL_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": str(self.request_id),
            "operation": str(self.operation),
            "ok": bool(self.ok),
            "reason": str(self.reason),
            "result": _jsonable(dict(self.result or {})),
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "runtime_plan_generation_authority": False,
            "shell_authority": False,
            "hidden_request_queue": False,
        }


class ResidentLocalControlServer:
    """Small authenticated loopback server owned by one Resident process."""

    def __init__(
        self,
        host: ResidentApplicationHost,
        inbox: ResidentRequestInbox,
        *,
        state_dir: str | Path,
        request_process_stop: StopRequest,
        started_at_ms: int,
        now_ms: NowMs | None = None,
        max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
        context_service: ResidentContextService | None = None,
        foreground_context_service: ResidentForegroundContextService | None = None,
        visual_context_service: ResidentVisualContextService | None = None,
        consultation_service: ResidentConsultationService | None = None,
        conversation_activation_service: KoyoriConversationActivationService | None = None,
        cognition_activation_ingress: CognitionActivationIngress | None = None,
        ra2_observation_activation: ResidentRA2BoundedObservationActivation | None = None,
        cognition_candidate_final_admission: CognitionCandidateFinalAdmissionBridge | None = None,
        cognition_semantic_composition_activation: CognitionSemanticCompositionActivation | None = None,
        cognition_semantic_composition_final_admission: CognitionSemanticCompositionFinalAdmissionBridge | None = None,
        external_integration_host: BoundedExternalIntegrationHost | None = None,
        human_demonstration_recording: HumanDemonstrationRecordingSessionService | None = None,
        teaching_session_service: TeachingSessionService | None = None,
        teaching_visual_probe_service: GuidedTeachingVisualPerceptionProbeService | None = None,
        teaching_failure_inspection_service: GuidedTeachingFailureInspectionBridgeService | None = None,
        teaching_correction_verification_service: GuidedTeachingCorrectionVerificationService | None = None,
        teaching_action_service: GuidedTeachingActionTeachingService | None = None,
        teaching_learning_feedback_service: GuidedTeachingVerifiedLearningFeedbackService | None = None,
        teaching_feedback_consumer_projection_service: GuidedTeachingVerifiedFeedbackConsumerProjectionService | None = None,
        teaching_feedback_candidate_review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService | None = None,
        teaching_feedback_consumer_dispatch_service: GuidedTeachingReviewedConsumerDispatchHubService | None = None,
        teaching_product_projection_service: GuidedTeachingProductProjectionService | None = None,
        teaching_turn_admission_service: GuidedTeachingTurnAdmissionService | None = None,
        teaching_conversation_mode_service: GuidedTeachingConversationModeService | None = None,
        teaching_actuation_context_service: GuidedTeachingActuationContextBindingService | None = None,
        teaching_turn_dispatch_service: GuidedTeachingTurnDispatchBridgeService | None = None,
        learning_session_service: LearningSessionService | None = None,
        learning_orchestration_service: ResidentLearningOrchestrationService | None = None,
        grounding_review_ingress_service: ResidentGroundingReviewIngressService | None = None,
        ambient_grounding_review_bridge_service: ResidentAmbientGroundingReviewBridgeService | None = None,
        learning_evidence_projection_service: ResidentLearningEvidenceProjectionOrchestrationService | None = None,
        ambient_learning_consolidation_service: ResidentAmbientLearningEvidenceConsolidationService | None = None,
        learned_capability_grounding_verification_service: ResidentLearnedCapabilityGroundingVerificationService | None = None,
        learned_capability_admission_installation_service: ResidentLearnedCapabilityAdmissionInstallationService | None = None,
        reviewed_learned_capability_admission_service: Any | None = None,
        temporal_wake_service: Any | None = None,
        temporal_wake_reentry_service: Any | None = None,
        demonstration_realization_authoring_service: ResidentDemonstrationRealizationAuthoringService | None = None,
        ambient_realization_authoring_service: ResidentAmbientRealizationAuthoringService | None = None,
        deterministic_body_action_authoring_service: DeterministicBodyActionAuthoringService | None = None,
        body_vocabulary_service: BodyVocabularyService | None = None,
        gameplay_io_profile_service: GameplayIOProfileService | None = None,
        verified_gameplay_skill_binding_service: VerifiedGameplaySkillBindingService | None = None,
        demonstration_realization_review_service: ResidentDemonstrationRealizationReviewService | None = None,
        activity_ledger_service: ActivityLedgerService | None = None,
        practice_permission_service: PracticePermissionService | None = None,
        practice_session_service: SupervisedAutonomousPracticeSessionService | None = None,
        practice_episode_service: AutonomousPracticeEpisodeProjectionService | None = None,
        practice_learning_feedback_service: PracticeLearningFeedbackService | None = None,
        learned_capability_registry_repository: LearnedCapabilityRegistryRepository | None = None,
        learned_capability_semantic_index_repository: LearnedCapabilitySemanticIndexRepository | None = None,
        resident_brain_lifecycle_health_provider: Callable[[], Mapping[str, Any]] | None = None,
        resident_brain_interaction_snapshot_provider: Callable[..., Mapping[str, Any]] | None = None,
        resident_brain_proposal_provider: Callable[..., Mapping[str, Any]] | None = None,
        resident_brain_user_reply_provider: Callable[..., Mapping[str, Any]] | None = None,
        resident_brain_memory_review_provider: Callable[..., Mapping[str, Any]] | None = None,
        body_proprioception_provider: Callable[[], Mapping[str, Any]] | None = None,
        device_health_admission_provider: Callable[..., Mapping[str, Any]] | None = None,
        max_client_handlers: int = DEFAULT_MAX_CLIENT_HANDLERS,
    ) -> None:
        self._host = host
        self._reviewed_learned_capability_admission_service = reviewed_learned_capability_admission_service
        self._temporal_wake_service = temporal_wake_service
        self._temporal_wake_reentry_service = temporal_wake_reentry_service
        self._inbox = inbox
        self._state_dir = Path(state_dir).expanduser().resolve(strict=False)
        self.endpoint_path = self._state_dir / RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME
        self._request_process_stop = request_process_stop
        self._started_at_ms = int(started_at_ms)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._max_message_bytes = max(4096, int(max_message_bytes))
        self._max_client_handlers = max(1, int(max_client_handlers))
        self._context_service = context_service
        self._foreground_context_service = foreground_context_service
        self._visual_context_service = visual_context_service
        self._consultation_service = consultation_service
        self._conversation_activation_service = conversation_activation_service
        self._cognition_activation_ingress = cognition_activation_ingress
        self._ra2_observation_activation = ra2_observation_activation
        self._cognition_candidate_final_admission = cognition_candidate_final_admission
        self._cognition_semantic_composition_activation = cognition_semantic_composition_activation
        self._cognition_semantic_composition_final_admission = cognition_semantic_composition_final_admission
        self._external_integration_host = external_integration_host
        self._human_demonstration_recording = human_demonstration_recording
        self._teaching_session_service = teaching_session_service
        self._teaching_visual_probe_service = teaching_visual_probe_service
        self._teaching_failure_inspection_service = teaching_failure_inspection_service
        self._teaching_correction_verification_service = teaching_correction_verification_service
        self._teaching_action_service = teaching_action_service
        self._teaching_learning_feedback_service = teaching_learning_feedback_service
        self._teaching_feedback_consumer_projection_service = teaching_feedback_consumer_projection_service
        self._teaching_feedback_candidate_review_service = teaching_feedback_candidate_review_service
        self._teaching_feedback_consumer_dispatch_service = teaching_feedback_consumer_dispatch_service
        self._teaching_product_projection_service = teaching_product_projection_service
        self._teaching_turn_admission_service = teaching_turn_admission_service
        self._teaching_conversation_mode_service = teaching_conversation_mode_service
        self._teaching_actuation_context_service = teaching_actuation_context_service
        self._teaching_turn_dispatch_service = teaching_turn_dispatch_service
        self._learning_session_service = learning_session_service
        self._learning_orchestration_service = learning_orchestration_service
        self._grounding_review_ingress_service = grounding_review_ingress_service
        self._ambient_grounding_review_bridge_service = ambient_grounding_review_bridge_service
        self._learning_evidence_projection_service = learning_evidence_projection_service
        self._ambient_learning_consolidation_service = ambient_learning_consolidation_service
        self._learned_capability_grounding_verification_service = learned_capability_grounding_verification_service
        self._learned_capability_admission_installation_service = learned_capability_admission_installation_service
        self._demonstration_realization_authoring_service = demonstration_realization_authoring_service
        self._ambient_realization_authoring_service = ambient_realization_authoring_service
        self._deterministic_body_action_authoring_service = deterministic_body_action_authoring_service
        self._body_vocabulary_service = body_vocabulary_service
        self._gameplay_io_profile_service = gameplay_io_profile_service
        self._verified_gameplay_skill_binding_service = verified_gameplay_skill_binding_service
        self._demonstration_realization_review_service = demonstration_realization_review_service
        self._activity_ledger_service = activity_ledger_service
        self._practice_permission_service = practice_permission_service
        self._practice_session_service = practice_session_service
        self._practice_start_lock = threading.Lock()
        self._practice_agenda = None
        self._agenda_worker = None
        # Only this Resident's latest agenda can supply a one-use experiment review.
        self._agenda_result = {}
        self._practice_episode_service = practice_episode_service
        self._practice_learning_feedback_service = practice_learning_feedback_service
        self._learned_capability_registry_repository = learned_capability_registry_repository
        self._learned_capability_semantic_index_repository = learned_capability_semantic_index_repository
        self._resident_brain_lifecycle_health_provider = resident_brain_lifecycle_health_provider
        self._resident_brain_interaction_snapshot_provider = resident_brain_interaction_snapshot_provider
        self._resident_brain_proposal_provider = resident_brain_proposal_provider
        self._resident_brain_user_reply_provider = resident_brain_user_reply_provider
        self._resident_brain_memory_review_provider = resident_brain_memory_review_provider
        self._body_proprioception_provider = body_proprioception_provider
        self._device_health_admission_provider = device_health_admission_provider
        self._external_agent_dialogue_service = (
            ExternalAgentDialogueService(external_integration_host, now_ms=self._now_ms)
            if external_integration_host is not None
            else None
        )
        self._external_agent_evidence_mediator = (
            ExternalAgentReadonlyEvidenceMediator(
                self._external_agent_dialogue_service,
                context_service,
                now_ms=self._now_ms,
            )
            if self._external_agent_dialogue_service is not None and context_service is not None
            else None
        )
        self._external_agent_visual_evidence_mediator = (
            ExternalAgentVisualEvidenceMediator(
                self._external_agent_dialogue_service,
                visual_context_service,
                now_ms=self._now_ms,
            )
            if self._external_agent_dialogue_service is not None and visual_context_service is not None
            else None
        )
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._endpoint: ResidentLocalControlEndpoint | None = None
        self._lifecycle_condition = threading.Condition(threading.Lock())
        self._accept_mutations = True
        self._inflight_mutations = 0
        self._model_release_admitted = False
        self._observation_configuration_admitted = False
        self._client_threads: set[threading.Thread] = set()
        self._dropped_client_count = 0

    @property
    def endpoint(self) -> ResidentLocalControlEndpoint | None:
        return self._endpoint

    def start(self) -> ResidentLocalControlEndpoint:
        if self._listener is not None:
            if self._endpoint is None:
                raise RuntimeError("control listener exists without endpoint")
            return self._endpoint
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        listener.settimeout(0.2)
        host, port = listener.getsockname()[:2]
        endpoint = ResidentLocalControlEndpoint(
            host=str(host),
            port=int(port),
            token=secrets.token_urlsafe(32),
            process_id=int(os.getpid()),
            started_at_ms=self._started_at_ms,
            state_dir=str(self._state_dir),
        )
        self._listener = listener
        self._endpoint = endpoint
        self._stop_event.clear()
        with self._lifecycle_condition:
            self._accept_mutations = True
            self._inflight_mutations = 0
            self._client_threads.clear()
            self._dropped_client_count = 0
        _atomic_write_json(self.endpoint_path, endpoint.to_dict())
        thread = threading.Thread(
            target=self._serve,
            name="koyori-resident-local-control",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return endpoint

    def begin_shutdown(self) -> None:
        """Stop admitting new mutation-producing requests, but keep reads alive.

        This is intentionally separate from ``close`` so the Resident process
        can publish STOPPING, reject new mutations, and give already-admitted
        mutations a bounded chance to finish *before* their backing services
        are closed.
        """

        with self._lifecycle_condition:
            self._accept_mutations = False
            self._lifecycle_condition.notify_all()

    def drain_mutations(self, *, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._lifecycle_condition:
            while self._inflight_mutations > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
                self._lifecycle_condition.wait(timeout=remaining)
            return True

    def lifecycle_snapshot(self) -> dict[str, Any]:
        with self._lifecycle_condition:
            return {
                "accepting_mutations": bool(self._accept_mutations),
                "inflight_mutations": int(self._inflight_mutations),
                "active_client_handlers": int(len(self._client_threads)),
                "max_client_handlers": int(self._max_client_handlers),
                "dropped_client_count": int(self._dropped_client_count),
            }

    def close(self, *, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + max(0.0, float(timeout))
        self.begin_shutdown()
        self.drain_mutations(timeout=max(0.0, deadline - time.monotonic()))
        if self._agenda_worker is not None and self._agenda_worker.is_alive():
            self._practice_agenda.request_practice_stop("stop")
            self._agenda_worker.join(timeout=max(0.0, deadline - time.monotonic()))
        self._stop_event.set()
        listener = self._listener
        self._listener = None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        self._thread = None
        current = threading.current_thread()
        while True:
            with self._lifecycle_condition:
                client_threads = [item for item in self._client_threads if item is not current]
            if not client_threads:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                break
            client_threads[0].join(timeout=remaining)
        self._endpoint = None
        if self._external_agent_dialogue_service is not None:
            self._external_agent_dialogue_service.close()
        try:
            self.endpoint_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _serve(self) -> None:
        listener = self._listener
        if listener is None:
            return
        while not self._stop_event.is_set():
            try:
                conn, _address = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lifecycle_condition:
                if len(self._client_threads) >= self._max_client_handlers:
                    self._dropped_client_count += 1
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue
            accepted_at = time.monotonic()
            thread = threading.Thread(
                target=self._serve_connection,
                args=(conn, accepted_at),
                name="koyori-resident-control-client",
                daemon=True,
            )
            with self._lifecycle_condition:
                self._client_threads.add(thread)
            try:
                thread.start()
            except Exception:
                with self._lifecycle_condition:
                    self._client_threads.discard(thread)
                    self._lifecycle_condition.notify_all()
                try:
                    conn.close()
                except OSError:
                    pass
                raise

    def _serve_connection(self, conn: socket.socket, accepted_at: float | None = None) -> None:
        background_work.record_elapsed("resident_control.server.handler_wait", accepted_at if accepted_at is not None else time.monotonic())
        try:
            conn.settimeout(DEFAULT_CLIENT_TIMEOUT_S)
            self._serve_one(conn)
        except (OSError, TimeoutError):
            # Client timeout/disconnect is not an unhandled worker failure. The
            # bounded diagnostic span retains the failed network phase.
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._lifecycle_condition:
                self._client_threads.discard(threading.current_thread())
                self._lifecycle_condition.notify_all()

    @observe_background_work("resident_control.server.request_total")
    def _serve_one(self, conn: socket.socket) -> None:
        buffer = bytearray()
        with background_work.span("resident_control.server.recv"):
            while len(buffer) <= self._max_message_bytes:
                chunk = conn.recv(min(65536, self._max_message_bytes + 1 - len(buffer)))
                if not chunk:
                    break
                buffer.extend(chunk)
                if b"\n" in chunk:
                    break
        if len(buffer) > self._max_message_bytes:
            response = ResidentLocalControlResponse("", "", False, CONTROL_REQUEST_TOO_LARGE, {})
        else:
            raw = bytes(buffer).split(b"\n", 1)[0]
            response = self.handle_message(raw)
        with background_work.span("resident_control.server.encode"):
            encoded = (json.dumps(response.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            if len(encoded) > self._max_message_bytes:
                encoded = (
                    json.dumps(
                        ResidentLocalControlResponse(
                            response.request_id,
                            response.operation,
                            False,
                            CONTROL_RESPONSE_TOO_LARGE,
                            {},
                        ).to_dict(),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    + "\n"
                ).encode("utf-8")
        with background_work.span("resident_control.server.send"):
            conn.sendall(encoded)

    def handle_message(self, raw: bytes) -> ResidentLocalControlResponse:
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ResidentLocalControlResponse("", "", False, CONTROL_INVALID_REQUEST, {})
        if not isinstance(decoded, Mapping):
            return ResidentLocalControlResponse("", "", False, CONTROL_INVALID_REQUEST, {})
        request = dict(decoded)
        try:
            _strict_keys(
                request,
                allowed={"schema", "request_id", "token", "operation", "payload"},
                required={"schema", "request_id", "token", "operation", "payload"},
            )
        except ValueError as exc:
            return ResidentLocalControlResponse(
                str(request.get("request_id", "") or ""),
                str(request.get("operation", "") or ""),
                False,
                CONTROL_INVALID_REQUEST,
                {"detail": str(exc)},
            )
        request_id = str(request.get("request_id", "") or "").strip()
        operation = str(request.get("operation", "") or "").strip()
        if request.get("schema") != RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA or not request_id:
            return ResidentLocalControlResponse(request_id, operation, False, CONTROL_INVALID_REQUEST, {})
        endpoint = self._endpoint
        if endpoint is None or not secrets.compare_digest(str(request.get("token", "") or ""), endpoint.token):
            return ResidentLocalControlResponse(request_id, operation, False, CONTROL_AUTH_FAILED, {})
        if operation not in RESIDENT_LOCAL_CONTROL_OPERATIONS:
            return ResidentLocalControlResponse(request_id, operation, False, CONTROL_UNKNOWN_OPERATION, {})
        mutation_admitted = False
        if operation not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS:
            with self._lifecycle_condition:
                if not self._accept_mutations:
                    return ResidentLocalControlResponse(
                        request_id,
                        operation,
                        False,
                        CONTROL_MUTATION_REJECTED_STOPPING,
                        {
                            "accepting_mutations": False,
                            "inflight_mutations": int(self._inflight_mutations),
                        },
                    )
                if getattr(self, "_observation_configuration_admitted", False) and operation in {
                    CONTROL_CONFIGURE_OBSERVATION, CONTROL_CONSULT, CONTROL_KOYORI_CHAT,
                    CONTROL_KOYORI_CHAT_OBSERVE, CONTROL_OBSERVE_ONCE, CONTROL_OBSERVE_FRESH_ONCE,
                    CONTROL_OBSERVE_ONCE_WITH_VISUAL, CONTROL_SUBMIT_SAVED_BLUEPRINT,
                    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL, CONTROL_INSTALLED_SKILL_INVOKE,
                    CONTROL_PRACTICE_SESSION_START, CONTROL_PRACTICE_SESSION_RESUME, CONTROL_PRACTICE_TASK_AGENDA_START,
                }:
                    return ResidentLocalControlResponse(request_id, operation, False, "OBSERVATION_CONFIGURATION_BUSY", {})
                if (operation == CONTROL_CONFIGURE_OBSERVATION and isinstance(request.get("payload"), Mapping)
                        and request["payload"].get("require_idle") is True):
                    if self._inflight_mutations or self._model_release_admitted:
                        return ResidentLocalControlResponse(request_id, operation, False, "OBSERVATION_CONFIGURATION_CONTROL_BUSY", {})
                    self._observation_configuration_admitted = True
                if operation == CONTROL_KOYORI_CHAT_RELEASE_MODEL:
                    if self._inflight_mutations or self._model_release_admitted:
                        return ResidentLocalControlResponse(request_id, operation, False, "OLLAMA_RELEASE_KOYORI_CONTROL_BUSY", {})
                    self._model_release_admitted = True
                elif self._model_release_admitted and operation in {
                    CONTROL_CONSULT, CONTROL_KOYORI_CHAT, CONTROL_KOYORI_CHAT_MODEL_SELECT, CONTROL_KOYORI_CHAT_OBSERVE,
                    CONTROL_SUBMIT_SAVED_BLUEPRINT, CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL, CONTROL_REPLY_CLARIFICATION,
                    CONTROL_TEACHING_CONVERSATION_TURN, CONTROL_TEACHING_TURN_ADMIT, CONTROL_TEACHING_TURN_DISPATCH,
                    CONTROL_TEACHING_ACTION_ATTEMPT, CONTROL_INSTALLED_SKILL_INVOKE,
                    CONTROL_PRACTICE_SESSION_START, CONTROL_PRACTICE_SESSION_RESUME, CONTROL_PRACTICE_TASK_AGENDA_START,
                }:
                    # Busy refusal only; stop/cancel and read-only controls remain
                    # available. No inference queue or Runner change is introduced.
                    return ResidentLocalControlResponse(request_id, operation, False, "OLLAMA_MODEL_RELEASE_IN_PROGRESS", {})
                self._inflight_mutations += 1
                mutation_admitted = True
        try:
            payload = _as_mapping(request.get("payload"), name="payload")
            with background_work.span("resident_control.server.dispatch." + operation):
                result = self._dispatch(operation, payload)
            with background_work.span("resident_control.server.project_result"):
                projected = _jsonable(result)
            return ResidentLocalControlResponse(request_id, operation, True, CONTROL_OK, projected)
        except ValueError as exc:
            return ResidentLocalControlResponse(
                request_id,
                operation,
                False,
                CONTROL_INVALID_PAYLOAD,
                {"detail": str(exc)},
            )
        except Exception as exc:
            return ResidentLocalControlResponse(
                request_id,
                operation,
                False,
                CONTROL_INTERNAL_ERROR,
                {"detail": f"{type(exc).__name__}: {exc}"},
            )
        finally:
            if mutation_admitted:
                with self._lifecycle_condition:
                    if operation == CONTROL_KOYORI_CHAT_RELEASE_MODEL:
                        self._model_release_admitted = False
                    if operation == CONTROL_CONFIGURE_OBSERVATION:
                        self._observation_configuration_admitted = False
                    self._inflight_mutations = max(0, self._inflight_mutations - 1)
                    self._lifecycle_condition.notify_all()

    def _external_trial_request(self, payload: dict[str, Any]) -> ResidentRunSavedBlueprintRequest:
        """Bind a Saved Blueprint trial to the existing local Desktop grant."""
        from automation_studio.computer_use_action import _high_impact_keys, window_policy
        from automation_studio.external_computer_use_grant import (
            load_active_external_computer_use_grant, resolve_grant_policy,
        )
        from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
        from automation_studio.services.window_service import WindowService

        authorization = _as_mapping(payload["external_trial"], name="external_trial")
        _strict_keys(authorization, allowed={"grant_id", "sha256", "dry_run"},
                     required={"grant_id", "sha256", "dry_run"})
        dry_run = authorization["dry_run"]
        if type(dry_run) is not bool or "run" in payload:
            raise ValueError("EXTERNAL_TRIAL_MODE_INVALID")
        path = Path(payload["project_path"])
        if not path.is_absolute() or not path.name.casefold().endswith(".blueprint_v2.json"):
            raise ValueError("MCP_BLUEPRINT_FILE_REQUIRED")

        def active_grant():
            grant, reason = load_active_external_computer_use_grant(self._state_dir)
            if grant is None:
                raise ValueError(reason)
            if grant.grant_id != authorization["grant_id"]:
                raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_SUPERSEDED")
            if not dry_run and not grant.confirmed_real_input:
                raise ValueError("COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED")
            return grant

        def admit_saved():
            active_grant()
            if not path.is_file() or file_sha256(path) != authorization["sha256"]:
                raise ValueError("EXTERNAL_TRIAL_BLUEPRINT_CHANGED")

        grant = active_grant()
        window_check = dispatch_check = None
        if not dry_run:
            from types import SimpleNamespace

            binding = self._host.window_target_snapshot() if grant.use_resident_bound_window else None
            policy = resolve_grant_policy(grant, resident_window_snapshot=binding)
            windows = WindowService()
            capture = ScreenMssHeadlessCaptureProvider()

            def window_check(window):
                try:
                    active_grant()
                except ValueError as exc:
                    return str(exc)
                if window is None or windows.is_window_minimized(window.hwnd):
                    return "COMPUTER_USE_WINDOW_NOT_OBSERVED"
                if "focus_window" not in policy.allowed_actions:
                    foreground = windows.foreground_window()
                    if foreground is None or foreground.hwnd != window.hwnd:
                        return "COMPUTER_USE_ACTION_NOT_ALLOWED"
                geometry = capture.scope_geometry(policy.monitor_index)
                reason, sensitive = window_policy(window, SimpleNamespace(region=geometry["region"], geometry=geometry),
                                                  policy)
                return reason or ("COMPUTER_USE_LOCAL_CONFIRMATION_REQUIRED" if sensitive else "")

            action_kinds = {
                "key_press": "key_press", "key_down": "key_press", "key_sequence": "key_sequence",
                "hotkey": "hotkey", "type_text": "type_text", "mouse_click": "click",
                "mouse_double_click": "double_click", "mouse_press": "click",
                "mouse_drag": "drag", "mouse_scroll": "scroll",
            }

            def dispatch_check(request, _moment):
                window = windows.foreground_window()
                reason = window_check(window)
                if not reason and request.hwnd and request.hwnd != window.hwnd:
                    reason = "COMPUTER_USE_WINDOW_FOCUS_CHANGED"
                kind = action_kinds.get(request.action, "")
                if kind == "click" and request.button == "right":
                    kind = "right_click"
                if not reason and kind not in policy.allowed_actions:
                    reason = "COMPUTER_USE_ACTION_NOT_ALLOWED"
                keys = request.metadata.get("keys") or ([request.key] if request.key else ())
                if not reason and kind in {"key_press", "key_sequence", "hotkey"} and _high_impact_keys(keys):
                    reason = "COMPUTER_USE_LOCAL_CONFIRMATION_REQUIRED"
                if not reason and kind in {"click", "right_click", "double_click", "drag", "scroll"}:
                    points = [(request.x, request.y)]
                    if kind == "drag":
                        endpoint = request.metadata.get("to_xy", {})
                        points.append((endpoint.get("x"), endpoint.get("y")))
                    left, top, width, height = window.client_rect.to_xywh()
                    if request.coordinate_space in {"window", "window_client"}:
                        left, top = 0, 0
                    if any(x is None or y is None or not (left <= x < left + width and top <= y < top + height)
                           for x, y in points):
                        reason = "COMPUTER_USE_POINT_OUTSIDE_CLIENT"
                return {"ok": not reason, "admitted": not reason, "reason": reason}

        return ResidentRunSavedBlueprintRequest(
            project_path=path,
            request_id=str(payload.get("request_id", "")),
            run=ResidentRunOptions(
                execution_mode=APPLICATION_MODE_DRY_RUN if dry_run else APPLICATION_MODE_LIVE_AUTO,
                operator_confirmed_real_input=not dry_run, human_takeover_priority=not dry_run,
                source_surface="external_blueprint_trial", requested_run_id=f"run_mcp_{uuid.uuid4().hex}",
            ),
            request_admission_check=admit_saved, execution_admission_check=admit_saved,
            input_dispatch_admission_check=dispatch_check, desktop_handoff_window_check=window_check,
            strategy_memory_commit_authorized=False,
            player1_activity_takeover_required=not dry_run,
        )

    def _model_release_occupancy(self, *, own_mutation: bool = False) -> dict[str, Any]:
        """Read known product occupancy only; never infer external Ollama idleness."""
        try:
            host = self._host.health().to_dict()
            if host.get("active_run_id") or host.get("run_thread_alive") or host.get("state") != "IDLE":
                return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_RUN_BUSY_OR_UNAVAILABLE"}
            consultation = self._consultation_service.health() if self._consultation_service is not None else {}
            if self._consultation_service is not None and (
                    type(consultation.get("active")) is not bool
                    or type(consultation.get("provider_host", {}).get("active_worker_count")) is not int
                    or consultation["provider_host"]["active_worker_count"] < 0):
                return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_USAGE_UNKNOWN"}
            if consultation.get("active") or consultation.get("provider_host", {}).get("active_worker_count", 0):
                return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_CONSULTATION_BUSY"}
            processing = self._inbox.health().to_dict().get("processing_request")
            if type(processing) is not bool:
                return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_USAGE_UNKNOWN"}
            if processing:
                return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_REQUEST_BUSY"}
            with self._lifecycle_condition:
                if self._inflight_mutations > int(own_mutation):
                    return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_CONTROL_BUSY"}
        except Exception:
            return {"blocked":True, "reason":"OLLAMA_RELEASE_KOYORI_USAGE_UNKNOWN"}
        return {"blocked":False, "reason":""}

    def _require_model_release_idle(self) -> None:
        occupancy = self._model_release_occupancy(own_mutation=True)
        if occupancy["blocked"]:
            raise RuntimeError(occupancy["reason"])

    def _activity_append(self, **kwargs: Any) -> None:
        if self._activity_ledger_service is not None:
            self._activity_ledger_service.append_best_effort(**kwargs)

    def _installed_skill_product_projection(self, *, limit: int = 256) -> dict[str, Any]:
        repository = self._learned_capability_registry_repository
        semantic_repository = self._learned_capability_semantic_index_repository
        if repository is None:
            raise RuntimeError("LEARNED_CAPABILITY_REGISTRY_UNAVAILABLE")
        if semantic_repository is None:
            raise RuntimeError("LEARNED_CAPABILITY_SEMANTIC_INDEX_UNAVAILABLE")

        max_results = max(1, min(512, int(limit)))
        query = LearnedCapabilityRegistryQuery.create(
            f"resident.control.installed_skill.catalog.{uuid.uuid4().hex}",
            max_results=max_results,
        )
        registry_result = repository.query(query, ensure_current=True).to_dict()
        semantic_state = dict(semantic_repository.synchronize() or {})
        if semantic_state.get("source_registry_revision") != registry_result.get("registry_revision"):
            raise ValueError("INSTALLED_SKILL_SEMANTIC_SNAPSHOT_STALE")

        context_provider = getattr(
            self._host, "current_observation_applicability_facts", None
        )
        if callable(context_provider):
            try:
                current_context = dict(context_provider() or {})
            except Exception as exc:
                current_context = {
                    "environment_contract_id": "",
                    "reason": (
                        "CURRENT_APPLICABILITY_CONTEXT_FAILED:"
                        f"{type(exc).__name__}:{exc}"
                    ),
                }
        else:
            current_context = {
                "environment_contract_id": "",
                "reason": "CURRENT_APPLICABILITY_CONTEXT_UNAVAILABLE",
            }

        matches = [
            dict(item)
            for item in list(registry_result.get("matches", []) or [])
            if isinstance(item, Mapping)
        ]
        semantic_by_key = {item["entry_key"]: item for item in semantic_state.get("entries", [])}
        for match in matches:
            entry = match["entry"]
            semantic = semantic_by_key.get(entry["entry_key"], {})
            if any(entry.get(key) != semantic.get(key) for key in (
                "entry_key", "capability_id", "revision", "content_hash",
            )):
                raise ValueError("INSTALLED_SKILL_SEMANTIC_ENTRY_STALE")
        eligibility_items: list[dict[str, Any]] = []
        for match in matches:
            entry = match.get("entry")
            entry = dict(entry) if isinstance(entry, Mapping) else {}
            side_effect = str(entry.get("side_effect_policy", "") or "").strip()
            projected = project_current_capability_eligibility(
                registry_matches=[match],
                semantic_index_snapshot=semantic_state,
                current_context=current_context,
                requested_side_effect_policy=side_effect,
            )
            eligibility_items.extend(
                dict(item)
                for item in list(projected.get("items", []) or [])
                if isinstance(item, Mapping)
            )

        catalog = project_installed_skill_catalog(
            registry_matches=matches,
            eligibility={
                "items": eligibility_items,
                "current_context": current_context,
            },
            semantic_index_snapshot=semantic_state,
        )
        catalog["registry_revision"] = str(
            registry_result.get("registry_revision", "") or ""
        )
        catalog["semantic_index_revision"] = str(
            semantic_state.get("semantic_index_revision", "") or ""
        )
        catalog["current_applicability_context"] = current_context
        catalog["truncated"] = len(matches) >= max_results
        for item in catalog["items"]:
            item["confirmation"] = {
                "entry": deepcopy(item["registry_entry"]),
                "registry_revision": catalog["registry_revision"],
                "registry_root": str(repository.root.resolve()),
                "semantic_index_revision": catalog["semantic_index_revision"],
                "resident_instance": {
                    "process_id": int(os.getpid()), "started_at_ms": self._started_at_ms,
                },
            }
        return catalog

    def conversation_self_context(self) -> dict[str, Any]:
        """Read existing owners only. No OC6 retrieval/synchronize or new admission."""
        from automation_studio.conversation_self_context import (
            MAX_SELF_CONTEXT_AGE_MS, project_conversation_self_context, unknown_conversation_self_context,
        )
        from automation_studio.input_backend_registry import default_input_backend_descriptor_registry

        def read(callback: Callable[[], Any]) -> dict[str, Any]:
            try:
                value = callback()
                return dict(value) if isinstance(value, Mapping) else {"read_error": "OWNER_UNKNOWN"}
            except Exception:
                return {"read_error": "OWNER_UNAVAILABLE"}

        started = int(self._now_ms())
        host = read(lambda: self._host.peek_body_sources()["host"])
        body = read(lambda: self._body_proprioception_provider())
        owner = self._learned_capability_registry_repository
        library = read(lambda: owner.library_repository.peek_metadata())
        registry = read(lambda: owner.peek_metadata())
        semantic = read(lambda: self._learned_capability_semantic_index_repository.peek_metadata())
        library_after = read(lambda: owner.library_repository.peek_metadata())
        if library.get("state_hash") != library_after.get("state_hash"):
            registry = {"read_error": "LIBRARY_CHANGED_DURING_READ"}
        descriptors = read(lambda: default_input_backend_descriptor_registry().snapshot())
        recent_run = None
        if host.get("last_terminal_run_id"):
            try:
                recent_run = self._host.snapshot(str(host["last_terminal_run_id"]))
            except Exception:
                pass
        after = read(lambda: self._host.peek_body_sources()["host"])
        now = int(self._now_ms())
        if now - started > MAX_SELF_CONTEXT_AGE_MS or now < started:
            return unknown_conversation_self_context(now_ms=now)
        projection = project_conversation_self_context(
            body=body, host=host, host_after=after, registry=registry, library=library,
            semantic=semantic, input_descriptors=descriptors, recent_run=recent_run, now_ms=now,
        )
        if os.environ.get("AUTOMATION_STUDIO_CA1_DIAGNOSTICS") == "1":
            projection["_diagnostics"] = {key: bool(value) and not value.get("read_error")
                for key, value in {"body": body, "host": after, "registry": registry, "library": library,
                                   "semantic": semantic, "descriptors": descriptors}.items()}
        return projection

    def _installed_skill_preview(
        self,
        *,
        user_text: str = "",
        limit: int = 256,
    ) -> dict[str, Any]:
        catalog = self._installed_skill_product_projection(limit=limit)
        match = (
            match_installed_skill_request(user_text, catalog)
            if str(user_text or "").strip()
            else {
                "schema": "installed_skill_natural_language_match_v0_1",
                "status": "NO_MATCH",
                "user_text": "",
                "selected": {},
                "candidates": [],
                "candidate_count": 0,
                "deterministic_matching": True,
                "model_selected_capability": False,
                "automatic_execution": False,
                "planner_authority": False,
                "execution_authority": False,
                "input_authority": False,
            }
        )
        return {
            "schema": "installed_skill_preview_v0_1",
            "ok": True,
            "catalog": catalog,
            "match": match,
            "read_only": True,
            "automatic_execution": False,
            "second_registry_truth": False,
            "planner_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def _installed_skill_invoke(
        self,
        *,
        user_text: str,
        expected_entry_key: str,
        expected_skill: Mapping[str, Any],
        run_payload: Any = None,
        request_id: str = "",
    ) -> dict[str, Any]:
        if self._cognition_semantic_composition_activation is None:
            raise RuntimeError("COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_UNAVAILABLE")
        if self._cognition_semantic_composition_final_admission is None:
            raise RuntimeError("COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_UNAVAILABLE")

        preview = self._installed_skill_preview(user_text=user_text, limit=512)
        match = dict(preview.get("match", {}) or {})
        selected = dict(match.get("selected", {}) or {})
        if match.get("status") != INSTALLED_SKILL_MATCHED or not selected:
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": True,
                "matched": False,
                "submitted": False,
                "reason": (
                    "INSTALLED_SKILL_AMBIGUOUS"
                    if str(match.get("status", "")) == "AMBIGUOUS"
                    else "INSTALLED_SKILL_NO_MATCH"
                ),
                "match": match,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        actual_entry_key = str(selected.get("entry_key", "") or "").strip()
        if (
            not str(expected_entry_key or "").strip()
            or actual_entry_key != str(expected_entry_key or "").strip()
            or not expected_skill
            or dict(expected_skill) != dict(selected.get("confirmation", {}) or {})
        ):
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": True,
                "matched": True,
                "submitted": False,
                "reason": "INSTALLED_SKILL_MATCH_CHANGED_RECONFIRM_REQUIRED",
                "skill": selected,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        if selected.get("currently_reusable_candidate") is not True:
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": True,
                "matched": True,
                "submitted": False,
                "reason": "INSTALLED_SKILL_CURRENTLY_NOT_APPLICABLE",
                "human_reason": str(
                    selected.get("blocking_summary", "")
                    or "这个技能当前不能安全复用。"
                ),
                "skill": selected,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        goal = exact_skill_goal_request(selected)
        confirmed_entry = LearnedCapabilityRegistryEntry.from_dict(goal["confirmed_entry"])
        confirmation = deepcopy(dict(expected_skill))
        repository = self._learned_capability_registry_repository
        repository.resolve_exact_entry(
            confirmed_entry,
            expected_registry_revision=confirmation["registry_revision"],
            expected_root=confirmation["registry_root"],
        )
        observed = self._host.observe_environment_fresh_once()
        scene_state = dict(observed.scene_state or {}) if observed.ok else {}
        if not scene_state:
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": False,
                "matched": True,
                "submitted": False,
                "reason": (
                    "INSTALLED_SKILL_FRESH_SCENE_UNAVAILABLE:"
                    + str(observed.reason or "UNKNOWN")
                ),
                "skill": selected,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        begin_context = getattr(
            self._host, "begin_fresh_cognition_applicability_context", None
        )
        if not callable(begin_context):
            raise RuntimeError("COGNITION_FRESH_GOAL_CONTEXT_UNAVAILABLE")
        product_context = begin_context()
        if product_context is None:
            raise RuntimeError("COGNITION_FRESH_GOAL_CONTEXT_UNAVAILABLE")
        goal_ref = str(getattr(product_context, "goal_id", "") or "").strip()
        if not goal_ref:
            raise RuntimeError("COGNITION_FRESH_GOAL_ID_UNAVAILABLE")

        activation = self._cognition_semantic_composition_activation.activate(
            scene_state=scene_state,
            product_context=product_context,
            goal_ref=goal_ref,
            goal_predicate=dict(goal["goal_predicate"]),
            goal_intent=str(goal["goal_intent"]),
            composition_family=str(goal["composition_family"]),
            side_effect_policy=str(goal["side_effect_policy"]),
            confirmed_entry=confirmed_entry,
            confirmed_registry_revision=confirmation["registry_revision"],
            confirmed_registry_root=confirmation["registry_root"],
            root_request_id=(
                str(request_id or "").strip()
                or f"installed-skill:{uuid.uuid4().hex}"
            ),
        )
        activation_payload = activation.to_dict()
        if not activation.activated:
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": bool(activation.ok),
                "matched": True,
                "submitted": False,
                "reason": str(activation.reason or "INSTALLED_SKILL_SA1_REJECTED"),
                "skill": selected,
                "activation": activation_payload,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        proposal = dict(activation_payload.get("proposal", {}) or {})
        proposal_id = str(proposal.get("proposal_id", "") or "").strip()
        proposal_steps = [
            dict(item)
            for item in list(proposal.get("steps", []) or [])
            if isinstance(item, Mapping)
        ]
        if (
            goal["target_entry_key"], goal["target_capability_id"],
            goal["target_revision"], goal["target_content_hash"],
        ) not in {
            tuple(str(item.get(key, "") or "").strip() for key in (
                "entry_key", "capability_id", "revision", "content_hash",
            ))
            for item in proposal_steps
        }:
            stale_claim = self._cognition_semantic_composition_activation.claim_latest_proposal(
                expected_proposal_id=proposal_id,
            )
            if stale_claim.claimed:
                self._cognition_semantic_composition_activation.retire_latest_proposal(
                    proposal_id=proposal_id,
                    claim_token=stale_claim.claim_token,
                )
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": True,
                "matched": True,
                "submitted": False,
                "reason": "INSTALLED_SKILL_SA1_DID_NOT_SELECT_REQUESTED_CAPABILITY",
                "skill": selected,
                "activation": activation_payload,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        claim = self._cognition_semantic_composition_activation.claim_latest_proposal(
            expected_proposal_id=proposal_id,
        )
        if not claim.claimed or claim.envelope is None:
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": True,
                "matched": True,
                "submitted": False,
                "reason": str(claim.reason or "INSTALLED_SKILL_SA1_CLAIM_FAILED"),
                "skill": selected,
                "activation": activation_payload,
                "automatic_fallback": False,
                "execution_authority": False,
                "input_authority": False,
            }

        try:
            current_observed = self._host.observe_environment_fresh_once()
            current_scene = (
                dict(current_observed.scene_state or {})
                if current_observed.ok
                else {}
            )
            if not current_scene:
                raise RuntimeError(
                    "INSTALLED_SKILL_SA2_FRESH_SCENE_UNAVAILABLE:"
                    + str(current_observed.reason or "UNKNOWN")
                )
            current_context = self._host.current_cognition_applicability_context()
            safe_id = "".join(
                ch if ch.isalnum() or ch in "-_ ." else "_"
                for ch in proposal_id
            ).replace(" ", "_")[:96] or "installed_skill"
            target = (
                self._state_dir
                / "installed_skill_invocations"
                / f"{safe_id}.{uuid.uuid4().hex[:12]}.blueprint_v2.json"
            )
            admission = (
                self._cognition_semantic_composition_final_admission.admit_and_materialize(
                    envelope=claim.envelope,
                    current_scene_state=current_scene,
                    current_applicability_context=current_context,
                    target_path=target,
                    now_ms=int(self._now_ms()),
                )
            )
            admission_payload = admission.to_dict()
            if admission.retire_candidate:
                self._cognition_semantic_composition_activation.retire_latest_proposal(
                    proposal_id=proposal_id,
                    claim_token=claim.claim_token,
                )
            else:
                self._cognition_semantic_composition_activation.release_latest_proposal_claim(
                    claim.claim_token
                )
            if not admission.materialized or admission.materialization is None:
                return {
                    "schema": "installed_skill_invoke_v0_1",
                    "ok": bool(admission.ok),
                    "matched": True,
                    "submitted": False,
                    "reason": str(admission.reason or "INSTALLED_SKILL_SA2_REJECTED"),
                    "skill": selected,
                    "activation": activation_payload,
                    "admission": admission_payload,
                    "automatic_fallback": False,
                    "execution_authority": False,
                    "input_authority": False,
                }

            saved_path = str(
                admission.materialization.target_blueprint_path
            )
            saved_identity = capture_saved_blueprint_executable_identity(saved_path)
            # SC4 has already proved each exact proposal step. Retain its existing
            # Registry entries for the application owner's final pre-Runner check.
            rows = repository.synchronize()
            retained_entries = tuple(
                LearnedCapabilityRegistryEntry.from_dict(raw)
                for raw in rows.get("entries", [])
                if raw.get("entry_key") in {step.entry_key for step in claim.envelope.proposal.steps}
            )
            if len(retained_entries) != len({step.entry_key for step in claim.envelope.proposal.steps}):
                raise ValueError("INSTALLED_SKILL_EXACT_PROPOSAL_ENTRY_MISSING")

            def revalidate_identity() -> None:
                semantic = self._learned_capability_semantic_index_repository.synchronize()
                if (semantic.get("source_registry_revision") != confirmation["registry_revision"]
                        or semantic.get("semantic_index_revision") != confirmation["semantic_index_revision"]):
                    raise ValueError("INSTALLED_SKILL_EXECUTION_SEMANTIC_SNAPSHOT_CHANGED")
                context = self._host.current_observation_applicability_facts()
                for entry in retained_entries:
                    eligibility = project_current_capability_eligibility(
                        registry_matches=[{"entry": entry.to_dict()}],
                        semantic_index_snapshot=semantic, current_context=context,
                        requested_side_effect_policy=entry.side_effect_policy,
                    )
                    if any(item.get("status") not in {"AVAILABLE_FOR_CURRENT_CONTEXT", "NEEDS_GOAL_CONTEXT"}
                           for item in eligibility.get("items", [])) or not eligibility.get("items"):
                        raise ValueError("INSTALLED_SKILL_EXECUTION_CURRENTLY_NOT_APPLICABLE")
                for entry in retained_entries:
                    repository.resolve_exact_entry(
                        entry, expected_registry_revision=confirmation["registry_revision"],
                        expected_root=confirmation["registry_root"],
                    )
                verify_current_saved_blueprint_executable_identity(saved_path, saved_identity)

            def revalidate_request() -> None:
                # Resident observation must finish before its existing active-task
                # capture handoff. Never start another observation during a run.
                observed = self._host.observe_environment_fresh_once()
                if not observed.ok or dict(observed.scene_state or {}).get("fresh") is not True:
                    raise ValueError("INSTALLED_SKILL_EXECUTION_FRESH_SCENE_REQUIRED")
                context = self._host.current_cognition_applicability_context()
                if context != claim.envelope.product_context:
                    raise ValueError("INSTALLED_SKILL_EXECUTION_GOAL_CONTEXT_CHANGED")
                fresh_plan = self._cognition_semantic_composition_activation.plan_for_revalidation(
                    envelope=claim.envelope, scene_state=dict(observed.scene_state), product_context=context,
                )
                if (not fresh_plan.ok or fresh_plan.proposal is None
                        or tuple(step.exact_ref() for step in fresh_plan.proposal.steps)
                        != tuple(step.exact_ref() for step in claim.envelope.proposal.steps)):
                    raise ValueError("INSTALLED_SKILL_EXECUTION_APPLICABILITY_CHANGED")
                revalidate_identity()

            submission = self._inbox.submit(
                ResidentRunSavedBlueprintRequest(
                    project_path=saved_path,
                    run=_run_options(run_payload),
                    request_id=str(request_id or ""),
                    request_admission_check=revalidate_request,
                    execution_admission_check=revalidate_identity,
                )
            )
            submission_payload = submission.to_dict()
            return {
                "schema": "installed_skill_invoke_v0_1",
                "ok": True,
                "matched": True,
                "materialized": True,
                "submitted": bool(submission.accepted),
                "reason": (
                    "INSTALLED_SKILL_SUBMITTED_TO_CANONICAL_PRODUCT"
                    if submission.accepted
                    else str(submission.reason or "INSTALLED_SKILL_SUBMISSION_REJECTED")
                ),
                "skill": selected,
                "activation": activation_payload,
                "admission": admission_payload,
                "submission": submission_payload,
                "saved_blueprint_path": saved_path,
                "automatic_fallback": False,
                "second_registry_truth": False,
                "second_planner": False,
                "second_runner": False,
                "direct_input": False,
                "canonical_product_submission": True,
            }
        except Exception:
            self._cognition_semantic_composition_activation.release_latest_proposal_claim(
                claim.claim_token
            )
            raise

    @staticmethod
    def _health_query(owner, read):
        with background_work.span("resident_control.health." + owner):
            return read()

    def _dispatch(self, operation: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if operation in {CONTROL_AUTHORED_SKILL_PROPOSE, CONTROL_AUTHORED_SKILL_CANDIDATE, CONTROL_AUTHORED_SKILL_APPROVE}:
            service = self._reviewed_learned_capability_admission_service
            if service is None:
                raise RuntimeError("REVIEWED_CAPABILITY_ADMISSION_SERVICE_UNAVAILABLE")
            if operation == CONTROL_AUTHORED_SKILL_CANDIDATE:
                _strict_keys(payload, allowed={"candidate_id"}, required={"candidate_id"})
                return service.authored_candidate(str(payload["candidate_id"]))
            if operation == CONTROL_AUTHORED_SKILL_PROPOSE:
                if set(payload) == {"run_ref", "capability_id"}:
                    return service.propose_saved_run(**dict(payload), evidence_owner=self._host)
                keys = {"blueprint_path", "blueprint_sha256", "run_ref", "proposer", "capability_id",
                    "semantic_contract", "postcondition_verification"}
                _strict_keys(payload, allowed=keys, required=keys)
                return service.propose_authored_candidate(**dict(payload), evidence_owner=self._host)
            keys = {"candidate_id", "expected_candidate_hash", "human_review_confirmed", "review_ref"}
            _strict_keys(payload, allowed=keys, required=keys)
            return service.approve_authored_candidate(**dict(payload), evidence_owner=self._host)
        if operation == CONTROL_WINDOW_TARGET_CANDIDATES:
            _strict_keys(payload, allowed={"limit"})
            return self._host.window_target_candidates(limit=int(payload.get("limit", 128)))
        if operation in {CONTROL_TEMPORAL_WAKE_STATUS, CONTROL_TEMPORAL_WAKE_SCHEDULE,
                         CONTROL_TEMPORAL_WAKE_CANCEL, CONTROL_TEMPORAL_WAKE_REASSESS}:
            wake = self._temporal_wake_service
            if wake is None:
                raise RuntimeError("TEMPORAL_WAKE_SERVICE_UNAVAILABLE")
            if operation == CONTROL_TEMPORAL_WAKE_STATUS:
                _strict_keys(payload, allowed={"after_cursor", "limit"})
                return {"wake": wake.snapshot(after_cursor=int(payload.get("after_cursor", 0)),
                            limit=max(1, min(64, int(payload.get("limit", 64))))),
                        "reentry": (self._temporal_wake_reentry_service.health()
                            if self._temporal_wake_reentry_service is not None else {}),
                        "execution_authority": False, "authorization_restored": False}
            if operation == CONTROL_TEMPORAL_WAKE_SCHEDULE:
                # The external surface cannot weaken the owner's default fresh
                # revalidation set or persist an execution request/authorization.
                _strict_keys(payload, allowed={"task_ref", "goal_ref", "due_at_ms", "checkpoint_ref",
                    "last_verified_step", "unknown_effect", "continuity_work_id", "wake_id"},
                    required={"task_ref", "goal_ref", "due_at_ms"})
                if isinstance(payload["due_at_ms"], bool) or not isinstance(payload["due_at_ms"], int):
                    raise ValueError("TEMPORAL_WAKE_DUE_AT_INTEGER_REQUIRED")
                if "unknown_effect" in payload and not isinstance(payload["unknown_effect"], bool):
                    raise ValueError("TEMPORAL_WAKE_UNKNOWN_EFFECT_BOOLEAN_REQUIRED")
                return wake.schedule(**dict(payload)).to_dict()
            if operation == CONTROL_TEMPORAL_WAKE_CANCEL:
                _strict_keys(payload, allowed={"wake_id"}, required={"wake_id"})
                return wake.cancel(str(payload["wake_id"])).to_dict()
            _strict_keys(payload, allowed=set())
            reentry = self._temporal_wake_reentry_service
            if reentry is None:
                raise RuntimeError("TEMPORAL_WAKE_REENTRY_SERVICE_UNAVAILABLE")
            host = self._host.health()
            if host.active_run_id or host.run_thread_alive:
                raise RuntimeError("TEMPORAL_WAKE_HOST_BUSY")
            return reentry.admit_next_pending()
        if operation == CONTROL_GOAL_PROVIDER_STATUS:
            _strict_keys(payload, allowed=set())
            return self._inbox.goal_provider_diagnostics()
        if operation == CONTROL_SAFETY_STATUS:
            _strict_keys(payload, allowed=set())
            return self._host.safety_recovery_status()
        if operation == CONTROL_RECOVER_SAFETY_QUARANTINE:
            _strict_keys(
                payload,
                allowed={
                    "operator_confirmed",
                    "expected_blocked_run_id",
                    "expected_host_epoch",
                    "operator_note",
                },
                required={"operator_confirmed"},
            )
            if type(payload["operator_confirmed"]) is not bool:
                raise ValueError("OPERATOR_CONFIRMATION_BOOLEAN_REQUIRED")
            return self._host.recover_from_safety_quarantine(
                operator_confirmed=payload["operator_confirmed"],
                expected_blocked_run_id=str(
                    payload.get("expected_blocked_run_id", "") or ""
                ),
                expected_host_epoch=str(payload.get("expected_host_epoch", "") or ""),
                operator_note=str(payload.get("operator_note", "") or ""),
            )
        if operation == CONTROL_HEALTH_SUMMARY:
            _strict_keys(payload, allowed=set())
            health = self._host.health().to_dict()
            keys = ("state", "accepting_submissions", "active_run_id", "run_thread_alive",
                "last_terminal_run_id", "last_terminal_reason", "last_error", "host_epoch")
            target = dict(health.get("window_target_binding", {}) or {})
            safety = dict(health.get("canonical_safety", {}) or {})
            return {"schema": "resident_health_summary_v0_1", "process_id": int(os.getpid()),
                "host": {k: health.get(k) for k in keys},
                "canonical_safety": safety,
                "window_target": {k: target.get(k) for k in ("status", "reason", "profile_id", "binding_generation")},
                "details_operation": CONTROL_HEALTH, "projection_only": True}
        if operation == CONTROL_CAPABILITIES:
            _strict_keys(payload, allowed=set())
            return {"schema": "resident_control_capabilities_v0_1", "projection_only": True,
                "operations": [{"operation": op,
                    "read_only": op in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS}
                    for op in sorted(RESIDENT_LOCAL_CONTROL_OPERATIONS)],
                "node_discovery_operation": CONTROL_AUTHORING_SEARCH,
                "runtime_preflight_operation": CONTROL_BLUEPRINT_PREFLIGHT,
                "runtime_authority_granted": False}
        if operation == CONTROL_AUTHORING_SEARCH:
            _strict_keys(payload, allowed={"search", "spec_ids", "categories", "capabilities",
                "role_tags", "execution_context", "limit"})
            from automation_studio.nodes.builtin import default_registry
            from automation_studio.blueprint_authoring_query import (
                BlueprintAuthoringQueryRequest, query_blueprint_authoring_capabilities)
            # Do not let a remote caller claim host capability presence. Unknown
            # availability stays unknown until contextual Blueprint preflight.
            return query_blueprint_authoring_capabilities(default_registry(),
                BlueprintAuthoringQueryRequest.build(**dict(payload)))
        if operation == CONTROL_BLUEPRINT_PREFLIGHT:
            _strict_keys(payload, allowed={"project_path", "execution_mode"}, required={"project_path"})
            return self._host.preflight_saved_blueprint(str(payload["project_path"]),
                execution_mode=str(payload.get("execution_mode", "dry_run")))
        if operation == CONTROL_DEVICE_HEALTH_ADMISSION:
            _strict_keys(payload, allowed={"workload", "device"}, required={"workload"})
            if self._device_health_admission_provider is None:
                raise RuntimeError("HEALTH_OWNER_UNAVAILABLE")
            return self._device_health_admission_provider(workload=payload["workload"], device=payload.get("device", ""))
        if operation == CONTROL_BODY_PROPRIOCEPTION:
            if payload:
                raise ValueError("BODY_PROPRIOCEPTION_TAKES_NO_ARGUMENTS")
            if self._body_proprioception_provider is None:
                raise RuntimeError("BODY_PROPRIOCEPTION_UNAVAILABLE")
            return self._body_proprioception_provider()
        if operation == CONTROL_BACKGROUND_WORK_DIAGNOSTICS:
            _strict_keys(payload, allowed=set())
            from automation_studio.background_work_diagnostics import background_work
            return background_work.snapshot()
        if operation == CONTROL_HEALTH:
            _strict_keys(payload, allowed=set())
            return {
                "process_id": int(os.getpid()),
                "host": self._health_query('host', lambda: self._host.health().to_dict()),
                "inbox": self._health_query('inbox', lambda: self._inbox.health().to_dict()),
                "activity_ledger": (self._health_query('activity_ledger', lambda: self._activity_ledger_service.health() if self._activity_ledger_service is not None else {})),
                "practice_permission": (self._health_query('practice_permission', lambda: self._practice_permission_service.status() if self._practice_permission_service is not None else {})),
                "practice_session": (self._health_query('practice_session', lambda: self._practice_session_service.status() if self._practice_session_service is not None else {})),
                "practice_episode": (self._health_query('practice_episode', lambda: self._practice_episode_service.status() if self._practice_episode_service is not None else {})),
                "teaching_session": (self._health_query('teaching_session', lambda: self._teaching_session_service.status() if self._teaching_session_service is not None else {})),
                "teaching_visual_probe": (self._health_query('teaching_visual_probe', lambda: self._teaching_visual_probe_service.status() if self._teaching_visual_probe_service is not None else {})),
                "teaching_failure_inspection": (self._health_query('teaching_failure_inspection', lambda: self._teaching_failure_inspection_service.status() if self._teaching_failure_inspection_service is not None else {})),
                "teaching_correction_verification": (self._health_query('teaching_correction_verification', lambda: self._teaching_correction_verification_service.status() if self._teaching_correction_verification_service is not None else {})),
                "teaching_action": (self._health_query('teaching_action', lambda: self._teaching_action_service.status() if self._teaching_action_service is not None else {})),
                "teaching_learning_feedback": (self._health_query('teaching_learning_feedback', lambda: self._teaching_learning_feedback_service.status() if self._teaching_learning_feedback_service is not None else {})),
                "teaching_feedback_consumer_projection": (self._health_query('teaching_feedback_consumer_projection', lambda: self._teaching_feedback_consumer_projection_service.status() if self._teaching_feedback_consumer_projection_service is not None else {})),
                "teaching_classroom_projection": (self._health_query('teaching_classroom_projection', lambda: self._teaching_product_projection_service.status() if self._teaching_product_projection_service is not None else {})),
                "teaching_conversation_mode": (self._health_query('teaching_conversation_mode', lambda: self._teaching_conversation_mode_service.status() if self._teaching_conversation_mode_service is not None else {})),
                "teaching_actuation_context": (self._health_query('teaching_actuation_context', lambda: self._teaching_actuation_context_service.status() if self._teaching_actuation_context_service is not None else {})),
                "context": self._health_query('context', lambda: self._context_service.health() if self._context_service is not None else {}),
                "visual_context": self._health_query('visual_context', lambda: self._visual_context_service.health() if self._visual_context_service is not None else {}),
                "consultation": self._health_query('consultation', lambda: self._consultation_service.health() if self._consultation_service is not None else {}),
                "resident_brain_lifecycle": (
                    self._health_query('resident_brain_lifecycle', lambda: self._resident_brain_lifecycle_health_provider()
                    if self._resident_brain_lifecycle_health_provider is not None
                    else {})
                ),
                "koyori_chat": self._health_query('koyori_chat', lambda: self._conversation_activation_service.health() if self._conversation_activation_service is not None else {}),
                "cognition_activation": self._health_query('cognition_activation', lambda: self._cognition_activation_ingress.health() if self._cognition_activation_ingress is not None else {}),
                "foreground_context": self._health_query('foreground_context', lambda: self._foreground_context_service.health() if self._foreground_context_service is not None else {}),
                "learned_capability_grounding_verification": (
                    self._health_query('learned_capability_grounding_verification', lambda: self._learned_capability_grounding_verification_service.status()
                    if self._learned_capability_grounding_verification_service is not None
                    else {})
                ),
                "demonstration_realization_authoring_available": self._demonstration_realization_authoring_service is not None,
                "external_agent_dialogue": (
                    self._health_query('external_agent_dialogue', lambda: self._external_agent_dialogue_service.health()
                    if self._external_agent_dialogue_service is not None
                    else {})
                ),
                "external_agent_evidence_mediation": (
                    self._health_query('external_agent_evidence_mediation', lambda: self._external_agent_evidence_mediator.health()
                    if self._external_agent_evidence_mediator is not None
                    else {})
                ),
                "external_agent_visual_evidence_mediation": (
                    self._health_query('external_agent_visual_evidence_mediation', lambda: self._external_agent_visual_evidence_mediator.health()
                    if self._external_agent_visual_evidence_mediator is not None
                    else {})
                ),
                "control": self._health_query('control', lambda: {
                    "schema": RESIDENT_LOCAL_CONTROL_SCHEMA,
                    "contract": RESIDENT_LOCAL_CONTROL_CONTRACT,
                    "endpoint_path": str(self.endpoint_path),
                    "loopback_only": True,
                    "token_required": True,
                    **self.lifecycle_snapshot(),
                }),
            }

        from automation_studio.resident_control import (
            UNHANDLED,
            dispatch_learning_and_gameplay_operation,
            dispatch_practice_and_ledger_operation,
            dispatch_teaching_operation,
        )
        if operation in {CONTROL_PRACTICE_TASK_AGENDA_START, CONTROL_PRACTICE_TASK_AGENDA_CONFIRM,
                         CONTROL_PRACTICE_SESSION_START}:
            # Serialize only acquisition of the AP1 slot. Stop/takeover never queue
            # behind a running task or an evidence write.
            with self._practice_start_lock:
                if self._agenda_worker is not None and self._agenda_worker.is_alive():
                    raise ValueError("B2_TASK_AGENDA_BUSY")
                if operation == CONTROL_PRACTICE_TASK_AGENDA_START and "confirmed_reversible_experiment" in payload:
                    review = self._agenda_result.get("exploration_request")
                    if not review or payload["confirmed_reversible_experiment"] != review:
                        raise ValueError("EXPLORATION_REVIEW_REQUIRED")
                return dispatch_practice_and_ledger_operation(self, operation, payload)
        for _domain_dispatch in (
            dispatch_teaching_operation,
            dispatch_practice_and_ledger_operation,
            dispatch_learning_and_gameplay_operation,
        ):
            _domain_result = _domain_dispatch(self, operation, payload)
            if _domain_result is not UNHANDLED:
                return _domain_result

        if operation == CONTROL_LEARNED_CAPABILITY_CATALOG:
            _strict_keys(
                payload,
                allowed={"semantic_terms", "side_effect_policy", "max_results"},
            )
            repository = self._learned_capability_registry_repository
            if repository is None:
                return {
                    "available": False,
                    "reason": "LEARNED_CAPABILITY_REGISTRY_UNAVAILABLE",
                    "matches": [],
                    "read_only": True,
                    "registry_truth_authority": False,
                    "execution_authority": False,
                }
            terms_raw = payload.get("semantic_terms", [])
            if not isinstance(terms_raw, list) or any(not isinstance(item, str) for item in terms_raw):
                raise ValueError("semantic_terms must be an array of strings")
            side_effect = str(payload.get("side_effect_policy", "") or "").strip()
            query = LearnedCapabilityRegistryQuery.create(
                f"resident.control.capability.catalog.{uuid.uuid4().hex}",
                semantic_terms=tuple(str(item) for item in terms_raw if str(item).strip()),
                allowed_side_effect_policies=((side_effect,) if side_effect else ()),
                max_results=max(1, min(512, int(payload.get("max_results", 256) or 256))),
            )
            result = repository.query(query, ensure_current=True).to_dict()
            snapshot = repository.snapshot(ensure_current=False)
            semantic_repository = self._learned_capability_semantic_index_repository
            if semantic_repository is None:
                semantic_state: Mapping[str, Any] = {}
                semantic_reason = "LEARNED_CAPABILITY_SEMANTIC_INDEX_UNAVAILABLE"
            else:
                try:
                    # This is the same derived semantic index used by SA1.  A
                    # synchronize may refresh the derived cache from Library truth;
                    # it creates no independent capability authority.
                    semantic_state = semantic_repository.synchronize()
                    semantic_reason = ""
                except Exception as exc:
                    semantic_state = {}
                    semantic_reason = (
                        "LEARNED_CAPABILITY_SEMANTIC_INDEX_REFRESH_FAILED:"
                        f"{type(exc).__name__}:{exc}"
                    )

            context_provider = getattr(
                self._host, "current_observation_applicability_facts", None
            )
            if callable(context_provider):
                try:
                    current_context = dict(context_provider() or {})
                except Exception as exc:
                    current_context = {
                        "environment_contract_id": "",
                        "reason": (
                            "CURRENT_APPLICABILITY_CONTEXT_FAILED:"
                            f"{type(exc).__name__}:{exc}"
                        ),
                    }
            else:
                current_context = {
                    "environment_contract_id": "",
                    "reason": "CURRENT_APPLICABILITY_CONTEXT_UNAVAILABLE",
                }

            eligibility = project_current_capability_eligibility(
                registry_matches=list(result.get("matches", []) or []),
                semantic_index_snapshot=semantic_state,
                current_context=current_context,
                requested_side_effect_policy=side_effect,
            )
            return {
                "available": True,
                "registry": snapshot,
                **result,
                "eligibility": eligibility,
                "semantic_index_available": bool(semantic_state),
                "semantic_index_reason": semantic_reason,
                "current_applicability_context": current_context,
                "read_only": True,
                "directory_crawl": False,
                "blueprint_body_parsed": False,
                "registry_truth_authority": False,
                "capability_promotion_authority": False,
                "execution_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "capture_authority": False,
                "input_authority": False,
            }

        if operation == CONTROL_INSTALLED_SKILL_PREVIEW:
            _strict_keys(payload, allowed={"text", "limit"})
            return self._installed_skill_preview(
                user_text=str(payload.get("text", "") or ""),
                limit=max(1, min(512, int(payload.get("limit", 256) or 256))),
            )

        if operation == CONTROL_INSTALLED_SKILL_INVOKE:
            _strict_keys(
                payload,
                allowed={"text", "expected_entry_key", "expected_skill", "run", "request_id", "conversation_session_guard"},
                required={"text", "expected_entry_key", "expected_skill"},
            )
            text_value = str(payload.get("text", "") or "").strip()
            entry_key = str(payload.get("expected_entry_key", "") or "").strip()
            if not text_value:
                raise ValueError("installed skill text must be non-empty")
            if not entry_key:
                raise ValueError("expected_entry_key must be non-empty")
            def invoke_confirmed_skill():
                return self._installed_skill_invoke(
                    user_text=text_value,
                    expected_entry_key=entry_key,
                    expected_skill=payload["expected_skill"],
                    run_payload=payload.get("run"),
                    request_id=str(payload.get("request_id", "") or ""),
                )
            if "conversation_session_guard" in payload:
                if self._conversation_activation_service is None:
                    raise RuntimeError("C2_SESSION_OWNER_UNAVAILABLE")
                return self._conversation_activation_service.with_session_proposal_guard(
                    payload["conversation_session_guard"], invoke_confirmed_skill, expected_intent="ACTION_REQUEST")
            return invoke_confirmed_skill()

        if operation == CONTROL_STATE_PROJECTION:
            _strict_keys(payload, allowed=set())
            host_health = self._host.health().to_dict()
            inbox_health = self._inbox.health().to_dict()
            active_run_id = str(host_health.get("active_run_id", "") or "")
            active_run = {}
            if active_run_id:
                snapshot = self._host.snapshot(active_run_id)
                if snapshot is not None:
                    active_run = _jsonable(snapshot)
            recent = [item.to_dict() for item in self._inbox.recent()]
            return project_resident_state(
                host_health=host_health,
                inbox_health=inbox_health,
                recent_submissions=recent,
                active_run=(active_run if isinstance(active_run, Mapping) else {}),
                consultation_health=(self._consultation_service.health() if self._consultation_service is not None else {}),
                now_ms=int(self._now_ms()),
            ).to_dict()

        if operation == CONTROL_SUBMIT_SAVED_BLUEPRINT:
            _strict_keys(payload, allowed={"project_path", "run", "request_id", "external_trial", "resumed_from_run_id"},
                         required={"project_path"})
            resume_id = payload.get("resumed_from_run_id", "")
            if resume_id:
                from automation_studio.run_reports import read_resume_plan
                options = _run_options(payload.get("run"))
                if ("external_trial" in payload or options.execution_mode != "live_auto"
                        or not options.operator_confirmed_real_input):
                    raise ValueError("RESUME_FRESH_LIVE_CONFIRMATION_REQUIRED")
                if self._host.safety_recovery_status()["quarantined"]:
                    raise ValueError("安全隔离中，无法续做")
                plan = read_resume_plan(resume_id)
                if plan["path"] != Path(payload["project_path"]).resolve():
                    raise ValueError("续做目标与源蓝图不一致")
                if plan["scope"] == "WINDOW":
                    binding = self._host.reresolve_window_target(reason="explicit_remaining_rounds")
                    if binding["status"] != "BOUND_RESOLVED":
                        raise ValueError("续做前请重新绑定并确认目标窗口")
            result = self._inbox.submit(
                self._external_trial_request(payload) if "external_trial" in payload else ResidentRunSavedBlueprintRequest(
                    project_path=str(payload["project_path"]),
                    run=_run_options(payload.get("run")),
                    resumed_from_run_id=resume_id,
                    player1_activity_takeover_required=bool(resume_id),
                    request_id=str(payload.get("request_id", "") or ""),
                )
            )
            result_payload = result.to_dict()
            project_path = str(payload["project_path"] or "")
            try:
                blueprint_hash = file_sha256(project_path)
            except Exception:
                blueprint_hash = _activity_safe_hash({"project_path": project_path})
            request_id = str(result_payload.get("request_id", "") or payload.get("request_id", "") or "")
            run_id = str(result_payload.get("run_id", "") or "")
            self._activity_append(
                event_key=f"goal-submitted:saved-blueprint:{request_id or blueprint_hash}:{run_id}",
                event_type=EVENT_GOAL_SUBMITTED,
                subject_ref=_activity_safe_ref("request", request_id or blueprint_hash),
                subject_hash=blueprint_hash,
                parent_refs=(),
                source_refs=(_activity_safe_ref("blueprint", blueprint_hash),) + ((_activity_safe_ref("run", run_id),) if run_id else ()),
                outcome="ACCEPTED" if bool(result_payload.get("accepted", False)) else str(result_payload.get("reason", "REJECTED") or "REJECTED"),
                authority_class=AUTHORITY_PRODUCT_REQUEST,
            )
            return result_payload

        if operation == CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL:
            _strict_keys(
                payload,
                allowed={
                    "seed_blueprint_path",
                    "target_blueprint_path",
                    "raw_goal_text",
                    "locale",
                    "run",
                    "authoring_mode",
                    "learned_behavior_paths",
                    "capability_blueprint_paths",
                    "project_name",
                    "provider_id",
                    "model_id",
                    "provider_timeout_ms",
                    "max_stages",
                    "max_connections",
                    "max_revisions",
                    "enable_advisor_escalation",
                    "disable_resident_advisor_policy",
                    "advisor_provider_id",
                    "advisor_model_id",
                    "advisor_timeout_ms",
                    "max_consultations",
                    "request_id",
                },
                required={"seed_blueprint_path", "target_blueprint_path", "raw_goal_text", "locale"},
            )
            learned = payload.get("learned_behavior_paths", None)
            if learned is not None:
                if not isinstance(learned, list) or not all(isinstance(item, str) for item in learned):
                    raise ValueError("learned_behavior_paths must be null or an array of strings")
                learned_paths: tuple[str, ...] | None = tuple(learned)
            else:
                learned_paths = None
            capabilities = payload.get("capability_blueprint_paths", None)
            if capabilities is not None:
                if not isinstance(capabilities, list) or not all(isinstance(item, str) for item in capabilities):
                    raise ValueError("capability_blueprint_paths must be null or an array of strings")
                capability_paths: tuple[str, ...] | None = tuple(capabilities)
            else:
                capability_paths = None
            result = self._inbox.submit(
                ResidentNaturalLanguageGoalRequest(
                    seed_blueprint_path=str(payload["seed_blueprint_path"]),
                    target_blueprint_path=str(payload["target_blueprint_path"]),
                    raw_goal_text=str(payload["raw_goal_text"]),
                    locale=str(payload["locale"]),
                    run=_run_options(payload.get("run")),
                    authoring_mode=str(payload.get("authoring_mode", AUTHORING_MODE_SINGLE_BEHAVIOR) or AUTHORING_MODE_SINGLE_BEHAVIOR),
                    learned_behavior_paths=learned_paths,
                    capability_blueprint_paths=capability_paths,
                    project_name=str(payload.get("project_name", "Resident Generalized Multi-stage Goal") or "Resident Generalized Multi-stage Goal"),
                    provider_id=str(payload.get("provider_id", "") or ""),
                    model_id=str(payload.get("model_id", "") or ""),
                    provider_timeout_ms=int(payload.get("provider_timeout_ms", 5000) or 5000),
                    max_stages=int(payload.get("max_stages", 12) or 12),
                    max_connections=int(payload.get("max_connections", 24) or 24),
                    max_revisions=int(payload.get("max_revisions", 3) or 3),
                    enable_advisor_escalation=bool(payload.get("enable_advisor_escalation", False)),
                    disable_resident_advisor_policy=bool(payload.get("disable_resident_advisor_policy", False)),
                    advisor_provider_id=str(payload.get("advisor_provider_id", "") or ""),
                    advisor_model_id=str(payload.get("advisor_model_id", "") or ""),
                    advisor_timeout_ms=int(payload.get("advisor_timeout_ms", 5000) or 5000),
                    max_consultations=int(payload.get("max_consultations", 1) or 1),
                    request_id=str(payload.get("request_id", "") or ""),
                )
            )
            result_payload = result.to_dict()
            request_id = str(result_payload.get("request_id", "") or payload.get("request_id", "") or "")
            raw_goal_hash = _activity_safe_hash({"raw_goal_text": str(payload.get("raw_goal_text", "") or "")})
            refs = []
            authored_path = str(result_payload.get("authored_blueprint_path", "") or "")
            if authored_path:
                try:
                    authored_hash = file_sha256(authored_path)
                except Exception:
                    authored_hash = _activity_safe_hash({"authored_blueprint_path": authored_path})
                refs.append(_activity_safe_ref("blueprint", authored_hash))
                self._activity_append(
                    event_key=f"blueprint-materialized:{request_id or authored_hash}:{authored_hash}",
                    event_type=EVENT_BLUEPRINT_MATERIALIZED,
                    subject_ref=_activity_safe_ref("blueprint", authored_hash),
                    subject_hash=authored_hash,
                    parent_refs=(_activity_safe_ref("goal-request", request_id or raw_goal_hash),),
                    source_refs=(),
                    outcome="MATERIALIZED",
                    authority_class=AUTHORITY_PRODUCT_REQUEST,
                )
            run_id = str(result_payload.get("run_id", "") or "")
            if run_id:
                refs.append(_activity_safe_ref("run", run_id))
            self._activity_append(
                event_key=f"goal-submitted:natural-language:{request_id or raw_goal_hash}",
                event_type=EVENT_GOAL_SUBMITTED,
                subject_ref=_activity_safe_ref("goal-request", request_id or raw_goal_hash),
                subject_hash=raw_goal_hash,
                parent_refs=(),
                source_refs=tuple(refs),
                outcome="ACCEPTED" if bool(result_payload.get("accepted", False)) else str(result_payload.get("reason", "REJECTED") or "REJECTED"),
                authority_class=AUTHORITY_PRODUCT_REQUEST,
            )
            return result_payload

        if operation == CONTROL_REQUEST_SNAPSHOT:
            _strict_keys(payload, allowed={"request_id"}, required={"request_id"})
            snapshot = self._inbox.snapshot(str(payload["request_id"]))
            return {"found": snapshot is not None, "submission": snapshot.to_dict() if snapshot is not None else {}}

        if operation == CONTROL_RECENT_REQUESTS:
            _strict_keys(payload, allowed={"limit"})
            limit = int(payload.get("limit", 20))
            if limit < 1 or limit > 100:
                raise ValueError("limit must be between 1 and 100")
            items = self._inbox.recent()[-limit:]
            return {"count": len(items), "submissions": [item.to_dict() for item in items]}

        if operation == CONTROL_PENDING_CLARIFICATIONS:
            _strict_keys(payload, allowed={"limit"})
            limit = int(payload.get("limit", 20))
            if limit < 1 or limit > 100:
                raise ValueError("limit must be between 1 and 100")
            items = self._inbox.pending_clarifications()[-limit:]
            return {
                "count": len(items),
                "clarifications": [item.to_dict() for item in items],
                "pending_execution_queue": False,
                "reply_requires_new_request": True,
            }

        if operation == CONTROL_PENDING_RESOLUTION_ESCALATIONS:
            _strict_keys(payload, allowed={"limit"})
            limit = int(payload.get("limit", 20))
            if limit < 1 or limit > 100:
                raise ValueError("limit must be between 1 and 100")
            items = self._inbox.pending_resolution_escalations()[-limit:]
            return {
                "count": len(items),
                "escalations": [item.to_dict() for item in items],
                "current_loop_may_continue": False,
                "higher_model_attempt_is_bounded_and_separately_authorized": True,
                "higher_model_recursive_retry_allowed": False,
                "human_intervention_fallback": True,
                "pending_execution_queue": False,
            }

        if operation == CONTROL_REPLY_CLARIFICATION:
            _strict_keys(
                payload,
                allowed={"clarification_id", "reply_text", "request_id"},
                required={"clarification_id", "reply_text"},
            )
            if not isinstance(payload.get("clarification_id"), str):
                raise ValueError("clarification_id must be a string")
            if not isinstance(payload.get("reply_text"), str):
                raise ValueError("reply_text must be a string")
            if payload.get("request_id", "") is not None and not isinstance(payload.get("request_id", ""), str):
                raise ValueError("request_id must be a string")
            result = self._inbox.reply_to_clarification(
                clarification_id=payload["clarification_id"],
                reply_text=payload["reply_text"],
                request_id=str(payload.get("request_id", "") or ""),
            )
            return result.to_dict()

        if operation == CONTROL_RUN_SNAPSHOT:
            _strict_keys(payload, allowed={"run_id", "summary_only"}, required={"run_id"})
            snapshot = self._host.snapshot(str(payload["run_id"]))
            if snapshot is not None and payload.get("summary_only") is True:
                # Select before asdict: trace, topology, capture diagnostics and events can exceed the IPC limit.
                from automation_studio.product_run_viewmodel import thaw_value

                def _thaw_mapping(raw: Any) -> dict[str, Any]:
                    thawed = thaw_value(raw) if raw else {}
                    return _jsonable(dict(thawed)) if isinstance(thawed, Mapping) else {}

                receipt_map = _thaw_mapping(getattr(snapshot, "receipt_summary", ()))
                run: dict[str, Any] = {
                    "run_id": snapshot.run_id,
                    "lifecycle_state": snapshot.lifecycle_state,
                    "terminal": bool(snapshot.terminal),
                    "terminal_reason": str(getattr(snapshot, "terminal_reason", "") or ""),
                    "source_blueprint_path": str(getattr(snapshot, "source_blueprint_path", "") or ""),
                    "result_summary": _thaw_mapping(getattr(snapshot, "result_summary", ())),
                    "receipt_summary": receipt_map,
                }
                ownership = getattr(snapshot, "input_ownership_summary", None)
                if ownership is not None:
                    own_details = _thaw_mapping(getattr(ownership, "details", ()))
                    own_summary: dict[str, Any] = {"status": str(getattr(ownership, "status", "") or "")}
                    for key in ("state", "clean"):
                        if key in own_details:
                            own_summary[key] = own_details[key]
                    run["input_ownership_summary"] = own_summary
                if progress := _thaw_mapping(getattr(snapshot, "task_progress", ())):
                    from automation_studio.run_health_summary import public_task_progress
                    done = progress["completed_rounds"]
                    if done >= 2 and done == progress["verified_rounds"] and done < progress["target_rounds"]:
                        progress["estimated_remaining_ms"] = round(
                            progress["elapsed_ms"] / done * (progress["target_rounds"] - done))
                    run["task_progress"] = public_task_progress(progress)
                if snapshot.terminal:
                    from automation_studio.run_reports import summarize_canonical_run_record

                    row = summarize_canonical_run_record(
                        {"run_id": snapshot.run_id, "terminal_reason": snapshot.terminal_reason,
                         **receipt_map}, {}, lifecycle_state=snapshot.lifecycle_state,
                    )
                    run["summary"] = {key: row[key] for key in (
                        "run_state", "effect_state", "cleanup_complete", "terminal_input_release_confirmed",
                        "error", "terminal_reason",
                    )}
                return {"found": True, "run": run}
            run = _jsonable(snapshot) if snapshot is not None else {}
            if progress := dict(run.get("task_progress") or ()):
                from automation_studio.run_health_summary import public_task_progress
                done = progress["completed_rounds"]
                if done >= 2 and done == progress["verified_rounds"] and done < progress["target_rounds"]:
                    progress["estimated_remaining_ms"] = round(
                        progress["elapsed_ms"] / done * (progress["target_rounds"] - done))
                run["task_progress"] = public_task_progress(progress)
            return {"found": snapshot is not None, "run": run}

        if operation == CONTROL_COMPLETED_RUN_SUMMARIES:
            _strict_keys(payload, allowed={"limit"})
            return {"runs": self._host.completed_run_summaries(payload.get("limit", 30))}

        if operation == CONTROL_RUN_COMMAND:
            _strict_keys(payload, allowed={"run_id", "command", "reason"}, required={"run_id", "command"})
            command = str(payload["command"] or "").strip().lower()
            if command not in RUN_COMMANDS:
                raise ValueError(f"command must be one of {sorted(RUN_COMMANDS)}")
            result = self._host.command(
                str(payload["run_id"]),
                command,
                reason=str(payload.get("reason", "") or ""),
            )
            return result.to_dict()

        if operation == CONTROL_ENVIRONMENT_SNAPSHOT:
            _strict_keys(payload, allowed={"include_capture_policy"})
            if "include_capture_policy" in payload and type(payload["include_capture_policy"]) is not bool:
                raise ValueError("include_capture_policy must be bool")
            result = self._host.environment_snapshot().to_dict()
            if payload.get("include_capture_policy"):
                try:
                    policy = self._host.observation_capture_policy(require_available=False)
                    if policy.get("configuration_revision") != result.get("configuration_revision"):
                        raise RuntimeError("OBSERVATION_CONFIGURATION_CHANGED")
                    result["capture_policy"] = policy
                except Exception as exc:
                    result["capture_policy_error"] = f"{type(exc).__name__}: {exc}"
            return result

        if operation == CONTROL_OBSERVE_ONCE:
            _strict_keys(payload, allowed=set())
            return self._host.observe_environment_once().to_dict()

        if operation == CONTROL_OBSERVE_FRESH_ONCE:
            _strict_keys(payload, allowed=set())
            return self._host.observe_environment_fresh_once().to_dict()

        if operation == CONTROL_OBSERVE_ONCE_WITH_VISUAL:
            _strict_keys(payload, allowed=set())
            if self._visual_context_service is None:
                raise RuntimeError("RESIDENT_VISUAL_CONTEXT_SERVICE_UNAVAILABLE")
            return self._visual_context_service.materialize_observation_evidence()

        if operation == CONTROL_CONFIGURE_OBSERVATION:
            _strict_keys(
                payload,
                allowed={
                    "mode",
                    "source_blueprint_path",
                    "low_frequency_interval_ms",
                    "observation_layer_paths",
                    "expected_configuration_revision",
                    "require_idle",
                    "expected_window_lease",
                },
                required={"mode"},
            )
            interval = payload.get("low_frequency_interval_ms", None)
            guards = {}
            if "expected_configuration_revision" in payload:
                revision = payload["expected_configuration_revision"]
                if type(revision) is not int or revision < 0:
                    raise ValueError("expected_configuration_revision must be a nonnegative int")
                guards["expected_configuration_revision"] = revision
            if "require_idle" in payload:
                if type(payload["require_idle"]) is not bool:
                    raise ValueError("require_idle must be bool")
                guards["require_idle"] = payload["require_idle"]
            if guards.get("require_idle"):
                for service in (self._consultation_service, self._conversation_activation_service):
                    if service is not None:
                        health = service.health()
                        if type(health.get("active")) is not bool or health["active"]:
                            raise RuntimeError("OBSERVATION_CONFIGURATION_CONSUMER_BUSY_OR_UNKNOWN")
            if "expected_window_lease" in payload:
                from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
                lease = ResolvedRuntimeWindowLease.from_dict(
                    _as_mapping(payload["expected_window_lease"], name="expected_window_lease")
                )
                self._host.validate_window_target_lease(lease)
            layer_paths_raw = payload.get("observation_layer_paths", None)
            if layer_paths_raw is not None and (
                not isinstance(layer_paths_raw, list)
                or any(not isinstance(item, str) for item in layer_paths_raw)
            ):
                raise ValueError("observation_layer_paths must be a list[str]")
            return self._host.configure_environment_observation(
                mode=str(payload["mode"]),
                source_blueprint_path=(
                    str(payload["source_blueprint_path"])
                    if payload.get("source_blueprint_path") not in (None, "")
                    else None
                ),
                low_frequency_interval_ms=(int(interval) if interval is not None else None),
                observation_layer_paths=(
                    list(layer_paths_raw)
                    if layer_paths_raw is not None
                    else None
                ),
                **guards,
            ).to_dict()

        if operation == CONTROL_WINDOW_TARGET_SNAPSHOT:
            _strict_keys(payload, allowed=set())
            return self._host.window_target_snapshot()

        if operation == CONTROL_WINDOW_TARGET_PROFILES:
            _strict_keys(payload, allowed=set())
            profiles = self._host.window_target_profiles()
            return {"count": len(profiles), "profiles": list(profiles)}

        if operation == CONTROL_WINDOW_TARGET_BIND_SELECTED:
            _strict_keys(
                payload,
                allowed={"hwnd", "profile_id", "display_name"},
                required={"hwnd"},
            )
            return self._host.bind_window_target_hwnd(
                int(payload.get("hwnd", 0) or 0),
                profile_id=str(payload.get("profile_id", "") or ""),
                display_name=str(payload.get("display_name", "") or ""),
            )

        if operation == CONTROL_WINDOW_TARGET_BIND_PROFILE:
            _strict_keys(payload, allowed={"profile_id"}, required={"profile_id"})
            return self._host.bind_window_target_profile(str(payload.get("profile_id", "") or ""))

        if operation == CONTROL_WINDOW_TARGET_RERESOLVE:
            _strict_keys(payload, allowed={"reason"})
            return self._host.reresolve_window_target(
                reason=str(payload.get("reason", "explicit_ui_reresolve") or "explicit_ui_reresolve")
            )

        if operation == CONTROL_WINDOW_TARGET_UNBIND:
            _strict_keys(payload, allowed={"reason"})
            return self._host.unbind_window_target(
                reason=str(payload.get("reason", "explicit_ui_unbind") or "explicit_ui_unbind")
            )

        if operation == CONTROL_WINDOW_TARGET_RESOLVE_LEASE:
            _strict_keys(payload, allowed={"role"}, required={"role"})
            lease = self._host.resolve_window_target_lease(str(payload.get("role", "") or ""))
            return {"lease": _jsonable(lease)}

        if operation == CONTROL_WINDOW_TARGET_VALIDATE_LEASE:
            _strict_keys(payload, allowed={"lease"}, required={"lease"})
            from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease

            lease = ResolvedRuntimeWindowLease.from_dict(
                _as_mapping(payload.get("lease"), name="lease")
            )
            window = self._host.validate_window_target_lease(lease)
            return {"valid": True, "window": _jsonable(window)}

        if operation == CONTROL_COGNITION_AMBIGUITY:
            _strict_keys(
                payload,
                allowed={"goal_ref", "subject_ref", "confidence_threshold", "semantic_terms", "refresh_observation"},
                required={"goal_ref", "subject_ref"},
            )
            if self._ra2_observation_activation is None:
                raise RuntimeError("RA2_BOUNDED_OBSERVATION_ACTIVATION_UNAVAILABLE")
            # ``refresh_observation`` remains an explicit caller-requested pre-refresh.
            # It consumes this request's single observation budget, so a subsequent RA2
            # REQUEST_OBSERVATION is retained rather than recursively observing again.
            pre_refreshed = bool(payload.get("refresh_observation", False))
            if pre_refreshed:
                observed = self._host.observe_environment_fresh_once()
                scene_state = dict(observed.scene_state or {}) if observed.ok else {}
                if not scene_state:
                    raise RuntimeError(f"COGNITION_FRESH_SCENE_STATE_UNAVAILABLE:{observed.reason}")
            else:
                environment = self._host.environment_snapshot().to_dict()
                scene_state = dict(environment.get("last_observation", {}) or {})
            if not scene_state:
                raise RuntimeError("COGNITION_CURRENT_SCENE_STATE_UNAVAILABLE")
            raw_terms = payload.get("semantic_terms", [])
            if not isinstance(raw_terms, (list, tuple)) or any(not isinstance(item, str) for item in raw_terms):
                raise ValueError("semantic_terms must be an array of strings")
            result = self._ra2_observation_activation.activate(
                scene_state=scene_state,
                goal_ref=str(payload.get("goal_ref", "") or ""),
                subject_ref=str(payload.get("subject_ref", "") or ""),
                confidence_threshold=float(payload.get("confidence_threshold", 0.70) or 0.70),
                semantic_terms=tuple(raw_terms),
                allow_one_observation=not pre_refreshed,
            )
            result_payload = result.to_dict()
            continuity = {
                "recorded": False,
                "terminalized": False,
                "reason": "RA2_CC1_CONTINUITY_UNAVAILABLE",
                "execution_authority": False,
                "automatic_resume": False,
            }
            recorder = getattr(self._host, "record_cognition_ambiguity_unresolved_work", None)
            if callable(recorder):
                try:
                    continuity = dict(recorder(result_payload) or {})
                except Exception as exc:
                    # CC1 bookkeeping is durable metadata only.  It may report a
                    # continuity failure, but it must never turn RA2 into an execution
                    # loop or mutate the bounded cognition result.
                    continuity = {
                        "recorded": False,
                        "terminalized": False,
                        "reason": f"RA2_CC1_CONTINUITY_FAILED:{type(exc).__name__}:{exc}",
                        "execution_authority": False,
                        "automatic_resume": False,
                    }
            result_payload["unresolved_work"] = continuity
            result_payload["restart_safe_continuity"] = bool(
                continuity.get("recorded", False) or continuity.get("terminalized", False)
            )
            result_payload["automatic_resume"] = False
            ra2 = dict(result_payload.get("ra2_result") or {})
            disposition = str(ra2.get("disposition", "") or result_payload.get("reason", "UNKNOWN"))
            goal_ref = str(payload.get("goal_ref", "") or "")
            subject_ref = str(payload.get("subject_ref", "") or "")
            continuity_refs = []
            work_id = str(continuity.get("work_id", "") or "")
            if work_id:
                continuity_refs.append(_activity_safe_ref("work", work_id))
            self._activity_append(
                event_key=f"goal-disposition:ra2:{goal_ref}:{subject_ref}:{disposition}:{_activity_safe_hash(ra2)}",
                event_type=EVENT_GOAL_DISPOSITION,
                subject_ref=_activity_safe_ref("goal", goal_ref),
                subject_hash=_activity_safe_hash({"goal_ref": goal_ref, "subject_ref": subject_ref}),
                parent_refs=(_activity_safe_ref("subject", subject_ref),),
                source_refs=tuple(continuity_refs),
                outcome=disposition or "UNKNOWN",
                authority_class=AUTHORITY_PRODUCT_REQUEST,
            )
            return result_payload

        if operation == CONTROL_COGNITION_SEMANTIC_COMPOSITION:
            _strict_keys(
                payload,
                allowed={
                    "goal_ref", "goal_predicate", "goal_intent", "composition_family",
                    "side_effect_policy", "root_request_id", "stepwise", "permitted_ids",
                    "observer_ids",
                },
                required={
                    "goal_predicate", "goal_intent", "composition_family",
                    "side_effect_policy"
                },
            )
            if self._cognition_semantic_composition_activation is None:
                raise RuntimeError("COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_UNAVAILABLE")
            raw_predicate = payload.get("goal_predicate")
            if not isinstance(raw_predicate, Mapping):
                raise ValueError("goal_predicate must be an object")
            stepwise = payload.get("stepwise", False)
            if not isinstance(stepwise, bool):
                raise ValueError("stepwise must be a boolean")
            raw_permitted = payload.get("permitted_ids")
            permitted_ids: tuple[str, ...] | None = None
            if raw_permitted is not None:
                if not isinstance(raw_permitted, (list, tuple)) or len(raw_permitted) > 64 or any(not isinstance(item, str) or not item.strip() for item in raw_permitted):
                    raise ValueError("permitted_ids must be a list of at most 64 non-empty strings")
                permitted_ids = tuple(item.strip() for item in raw_permitted)
            raw_observers = payload.get("observer_ids")
            observer_ids: tuple[str, ...] = ()
            if raw_observers is not None:
                if not isinstance(raw_observers, (list, tuple)) or len(raw_observers) > 16 or any(not isinstance(item, str) or not item.strip() for item in raw_observers):
                    raise ValueError("observer_ids must be a list of at most 16 non-empty strings")
                observer_ids = tuple(item.strip() for item in raw_observers)

            # SA1 always starts from one fresh Resident-owned observation.  The caller
            # cannot inject a SceneState or claim capture authority through this control
            # operation.  Product applicability context is also host-owned.
            def _observe_for_plan(paths: set[str]):
                if not observer_ids:
                    return self._host.observe_environment_fresh_once()
                from automation_studio.unified_perception import SceneFactDemand, resident_fact_demand
                demand = SceneFactDemand(observer_ids, paths, lambda: "")
                token = resident_fact_demand.set(demand)
                try:
                    return self._host.observe_environment_fresh_once()
                finally:
                    resident_fact_demand.reset(token)

            initial_paths: set[str] = set()
            if isinstance(raw_predicate.get("scene_path"), str) and raw_predicate["scene_path"].strip():
                initial_paths.add(raw_predicate["scene_path"].strip())
            observed = _observe_for_plan(initial_paths) if observer_ids else self._host.observe_environment_fresh_once()
            scene_state = dict(observed.scene_state or {}) if observed.ok else {}
            if not scene_state:
                raise RuntimeError(f"COGNITION_SEMANTIC_FRESH_SCENE_UNAVAILABLE:{observed.reason}")
            caller_goal_ref = str(payload.get("goal_ref", "") or "").strip()
            if caller_goal_ref:
                # Backward-compatible explicit-goal path.  The caller may refer only
                # to an already product-owned context; SA1 will reject any mismatch.
                product_context = self._host.current_cognition_applicability_context()
                goal_ref = caller_goal_ref
                goal_identity_product_owned = False
            else:
                # Normal fresh semantic Goal ingress: the caller supplies intent +
                # predicate only.  Resident mints Goal identity and derives
                # environment/scope from its current read-only observation source.
                # This creates no Blueprint, RuntimePlan, Runner work, or input.
                begin_context = getattr(
                    self._host, "begin_fresh_cognition_applicability_context", None
                )
                if not callable(begin_context):
                    raise RuntimeError("COGNITION_FRESH_GOAL_CONTEXT_UNAVAILABLE")
                product_context = begin_context()
                if product_context is None:
                    raise RuntimeError("COGNITION_FRESH_GOAL_CONTEXT_UNAVAILABLE")
                goal_ref = str(getattr(product_context, "goal_id", "") or "").strip()
                if not goal_ref:
                    raise RuntimeError("COGNITION_FRESH_GOAL_ID_UNAVAILABLE")
                goal_identity_product_owned = True

            experience_scores: dict[str, dict[str, Any]] = {}
            goal_intent_text = str(payload.get("goal_intent", "") or "")
            ap2_records: Sequence[Mapping[str, Any]] = ()
            if self._practice_episode_service is not None and hasattr(self._practice_episode_service, "store"):
                try:
                    ap2_records = self._practice_episode_service.store.snapshot().records
                except (OSError, ValueError):
                    ap2_records = ()
            strategy_snap: Mapping[str, Any] | None = None
            strategy_getter = getattr(self._host, "strategy_memory_snapshot", None)
            if callable(strategy_getter):
                try:
                    raw_strategy = strategy_getter()
                    if isinstance(raw_strategy, Mapping):
                        strategy_snap = raw_strategy
                except (OSError, ValueError):
                    strategy_snap = None
            if ap2_records or (strategy_snap and strategy_snap.get("episodes")):
                from automation_studio.practice_learning_feedback import (
                    extract_scene_context_features,
                    project_capability_experience_scores,
                )

                exp_projection = project_capability_experience_scores(
                    practice_episodes=ap2_records,
                    strategy_memory_snapshot=strategy_snap,
                    goal_intent=goal_intent_text,
                    current_context_features=extract_scene_context_features(scene_state),
                    now_ms=int(self._now_ms()),
                )
                experience_scores = dict(exp_projection.get("scores") or {})

            result = self._cognition_semantic_composition_activation.activate(
                scene_state=scene_state,
                product_context=product_context,
                goal_ref=goal_ref,
                goal_predicate=dict(raw_predicate),
                goal_intent=goal_intent_text,
                composition_family=str(payload.get("composition_family", "") or ""),
                side_effect_policy=str(payload.get("side_effect_policy", "") or ""),
                root_request_id=str(payload.get("root_request_id", "") or ""),
                permitted_ids=permitted_ids,
                experience_scores=experience_scores,
                stepwise=stepwise,
            )
            if observer_ids and not result.activated:
                missing_diag = {
                    str(item).split(":", 1)[1]
                    for item in (result.planning_result or {}).get("diagnostics", ())
                    if isinstance(item, str) and item.startswith("MISSING_SCENE_PATH:")
                }
                if missing_diag - initial_paths:
                    follow = _observe_for_plan(initial_paths | missing_diag)
                    follow_scene = dict(follow.scene_state or {}) if follow.ok else {}
                    if follow_scene:
                        scene_state = follow_scene
                        result = self._cognition_semantic_composition_activation.activate(
                            scene_state=scene_state,
                            product_context=product_context,
                            goal_ref=goal_ref,
                            goal_predicate=dict(raw_predicate),
                            goal_intent=goal_intent_text,
                            composition_family=str(payload.get("composition_family", "") or ""),
                            side_effect_policy=str(payload.get("side_effect_policy", "") or ""),
                            root_request_id=str(payload.get("root_request_id", "") or ""),
                            permitted_ids=permitted_ids,
                            experience_scores=experience_scores,
                            stepwise=stepwise,
                        )
            result_payload = result.to_dict()
            planning_dict = dict(result_payload.get("planning_result") or {})
            proposal_dict = dict(result_payload.get("proposal") or {})
            missing_scene_paths = sorted({
                str(item).split(":", 1)[1]
                for item in planning_dict.get("diagnostics", ())
                if isinstance(item, str) and item.startswith("MISSING_SCENE_PATH:")
            })
            available_observers: list[str] = []
            try:
                env_getter = getattr(self._host, "environment_snapshot", None)
                env_snap = env_getter() if callable(env_getter) else {}
                env_dict = env_snap.to_dict() if hasattr(env_snap, "to_dict") else (dict(env_snap) if isinstance(env_snap, Mapping) else {})
                source_bp = str(env_dict.get("source_blueprint_path", "") or "")
                if source_bp:
                    from automation_studio.semantic_observation_product_contract import inspect_semantic_observation_blueprint
                    info = inspect_semantic_observation_blueprint(
                        source_bp,
                        observation_layer_paths=env_dict.get("observation_layer_paths") or (),
                    )
                    available_observers = list(info.observer_ids)
            except (OSError, ValueError, RuntimeError):
                available_observers = []

            def _public_steps(raw_steps):
                return [
                    {
                        "ordinal": int(step.get("ordinal", idx)),
                        "capability_id": str(step.get("capability_id", "")),
                        "revision": str(step.get("revision", "")),
                        "establishes_scene_path": str(step.get("establishes_scene_path", "")),
                        "establishes_fact_key": str(step.get("establishes_fact_key", "")),
                    }
                    for idx, step in enumerate(raw_steps or (), 1)
                    if isinstance(step, Mapping)
                ]

            planned_step_scores = [
                {
                    "entry_key": str(step.get("entry_key", "")),
                    "reliability_score": experience_scores[str(step["entry_key"])]["reliability_score"],
                    "verified_successes": experience_scores[str(step["entry_key"])]["verified_successes"],
                    "verified_failures": experience_scores[str(step["entry_key"])]["verified_failures"],
                    "median_duration_ms": experience_scores[str(step["entry_key"])]["median_duration_ms"],
                }
                for step in (proposal_dict.get("planned_route") or proposal_dict.get("steps") or ())
                if isinstance(step, Mapping) and str(step.get("entry_key", "")) in experience_scores
            ]
            plan_summary = {
                "activated": bool(result.activated),
                "reason": str(result.reason or ""),
                "goal_already_satisfied": str(result.reason or "") == "GOAL_ALREADY_SATISFIED",
                "steps": _public_steps(proposal_dict.get("steps")),
                "planned_route": _public_steps(proposal_dict.get("planned_route") or proposal_dict.get("steps")),
                "missing_scene_paths": missing_scene_paths,
                "runtime_candidate": planning_dict.get("runtime_candidate"),
                "target_resolution": planning_dict.get("target_resolution"),
                "available_observers": available_observers,
                "experience_summary": {
                    "scored_entry_count": len(experience_scores),
                    "ranking_applied": "EXPERIENCE_RANKING_APPLIED" in tuple(planning_dict.get("diagnostics", ()) or ()),
                    "planned_step_scores": planned_step_scores,
                },
                "execution_authority": False,
                "real_input": False,
            }
            result_payload["plan_summary"] = plan_summary
            result_payload["goal_identity_product_owned"] = bool(goal_identity_product_owned)
            result_payload["product_goal_context"] = (
                product_context.to_dict()
                if hasattr(product_context, "to_dict")
                else {}
            )
            result_payload["explicit_materialization_required"] = bool(result.activated)
            result_payload["automatic_materialization"] = False
            result_payload["automatic_run_submission"] = False
            result_payload["next_product_operation"] = ""
            proposal = dict(result_payload.get("proposal") or {})
            capability_refs = []
            for step in list(proposal.get("steps", []) or []):
                if isinstance(step, Mapping) and str(step.get("capability_id", "") or ""):
                    capability_refs.append(_activity_safe_ref("capability", str(step["capability_id"])))
            proposal_id = str(proposal.get("proposal_id", "") or "")
            scene_hash = _activity_safe_hash(scene_state)
            product_context_payload = (
                product_context.to_dict()
                if hasattr(product_context, "to_dict")
                else {}
            )
            goal_source_refs = [_activity_safe_ref("scene-state", scene_hash)]
            environment_contract_id = str(product_context_payload.get("environment_contract_id", "") or "")
            learning_scope_id = str(product_context_payload.get("learning_scope_id", "") or "")
            if environment_contract_id:
                goal_source_refs.append(_activity_safe_ref("environment-contract", environment_contract_id))
            if learning_scope_id:
                goal_source_refs.append(_activity_safe_ref("learning-scope", learning_scope_id))
            self._activity_append(
                event_key=f"goal-submitted:semantic:{goal_ref}:{_activity_safe_hash(dict(raw_predicate))}",
                event_type=EVENT_GOAL_SUBMITTED,
                subject_ref=_activity_safe_ref("goal", goal_ref),
                subject_hash=_activity_safe_hash(dict(raw_predicate)),
                parent_refs=(),
                source_refs=tuple(goal_source_refs),
                outcome="ACCEPTED",
                authority_class=AUTHORITY_PRODUCT_REQUEST,
            )
            self._activity_append(
                event_key=f"semantic-proposal:{proposal_id or _activity_safe_hash(proposal or result_payload)}",
                event_type=EVENT_SEMANTIC_PROPOSAL,
                subject_ref=_activity_safe_ref("proposal", proposal_id or goal_ref),
                subject_hash=_activity_safe_hash(proposal or result_payload),
                parent_refs=(_activity_safe_ref("goal", goal_ref),),
                source_refs=tuple(capability_refs) + (_activity_safe_ref("scene-state", scene_hash),),
                outcome="PROPOSED" if bool(result.activated) else str(result_payload.get("reason", "NO_ACTION") or "NO_ACTION"),
                authority_class=AUTHORITY_PRODUCT_REQUEST,
            )
            self._activity_append(
                event_key=f"goal-disposition:semantic:{goal_ref}:{_activity_safe_hash(proposal or result_payload)}",
                event_type=EVENT_GOAL_DISPOSITION,
                subject_ref=_activity_safe_ref("goal", goal_ref),
                subject_hash=_activity_safe_hash(dict(raw_predicate)),
                parent_refs=(),
                source_refs=tuple(capability_refs),
                outcome="PROPOSED" if bool(result.activated) else str(result_payload.get("reason", "NO_ACTION") or "NO_ACTION"),
                authority_class=AUTHORITY_PRODUCT_REQUEST,
            )
            return result_payload

        if operation == CONTROL_COGNITION_BELIEF_EVALUATE:
            _strict_keys(
                payload,
                allowed={
                    "hypotheses", "scout_questions", "elapsed_ms", "commit_threshold",
                    "inference_threshold", "hedge_goal_predicate", "observer_ids",
                    "goal_intent", "composition_family", "side_effect_policy", "permitted_ids",
                },
                required={"hypotheses"},
            )
            raw_hyps = payload.get("hypotheses")
            if not isinstance(raw_hyps, (list, tuple)) or not (1 <= len(raw_hyps) <= 32):
                raise ValueError("hypotheses must be a list of 1..32 objects")
            raw_scouts = payload.get("scout_questions", ())
            if not isinstance(raw_scouts, (list, tuple)) or len(raw_scouts) > 32:
                raise ValueError("scout_questions must be a list of at most 32 objects")
            raw_observers = payload.get("observer_ids")
            observer_ids: tuple[str, ...] = ()
            if raw_observers is not None:
                if not isinstance(raw_observers, (list, tuple)) or len(raw_observers) > 16 or any(not isinstance(item, str) or not item.strip() for item in raw_observers):
                    raise ValueError("observer_ids must be a list of at most 16 non-empty strings")
                observer_ids = tuple(item.strip() for item in raw_observers)

            from automation_studio.cognitive_state import (
                ScoutQuestionSpec,
                WorldHypothesisSpec,
                create_cognitive_state,
                update_belief_state,
            )

            hyp_specs = []
            needed_paths: set[str] = set()
            for item in raw_hyps:
                if not isinstance(item, Mapping):
                    raise ValueError("each hypothesis must be an object")
                exp_facts = dict(item.get("expected_facts") or {})
                needed_paths.update(str(k) for k in exp_facts)
                tw = item.get("time_window_ms")
                time_window = (int(tw[0]), int(tw[1])) if isinstance(tw, (list, tuple)) and len(tw) == 2 else None
                hyp_specs.append(
                    WorldHypothesisSpec(
                        hypothesis_id=str(item.get("hypothesis_id", "") or ""),
                        proposition=str(item.get("proposition", "") or item.get("hypothesis_id", "")),
                        prior_probability=float(item.get("prior_probability", 0.0)),
                        expected_facts=exp_facts,
                        inferred_facts=dict(item.get("inferred_facts") or {}),
                        time_window_ms=time_window,
                        stale_decay=float(item.get("stale_decay", 0.25)),
                        recommended_goal_predicate=(
                            dict(item["recommended_goal_predicate"])
                            if isinstance(item.get("recommended_goal_predicate"), Mapping)
                            else None
                        ),
                    )
                )
            scout_specs = []
            for item in raw_scouts:
                if not isinstance(item, Mapping):
                    raise ValueError("each scout_question must be an object")
                spaths = tuple(str(p).strip() for p in (item.get("scene_paths") or ()) if str(p).strip())
                needed_paths.update(spaths)
                scout_specs.append(
                    ScoutQuestionSpec(
                        question_id=str(item.get("question_id", "") or ""),
                        question=str(item.get("question", "") or item.get("question_id", "")),
                        scene_paths=spaths,
                        scout_goal_predicate=dict(item.get("scout_goal_predicate") or {}),
                        cost=float(item.get("cost", 1.0)),
                    )
                )

            if observer_ids:
                from automation_studio.unified_perception import SceneFactDemand, resident_fact_demand

                demand = SceneFactDemand(observer_ids, needed_paths, lambda: "")
                token = resident_fact_demand.set(demand)
                try:
                    observed = self._host.observe_environment_fresh_once()
                finally:
                    resident_fact_demand.reset(token)
            else:
                observed = self._host.observe_environment_fresh_once()
            scene_state = dict(observed.scene_state or {}) if observed.ok else {}
            if not scene_state:
                raise RuntimeError(f"COGNITION_BELIEF_FRESH_SCENE_UNAVAILABLE:{observed.reason}")

            now_ms = int(self._now_ms())
            base_state = create_cognitive_state(goal_ref="goal.belief_evaluation", now_ms=now_ms)
            belief = update_belief_state(
                base_state,
                scene_state=scene_state,
                hypotheses=hyp_specs,
                scout_questions=scout_specs,
                elapsed_ms=payload.get("elapsed_ms"),
                commit_threshold=float(payload.get("commit_threshold", 0.85)),
                inference_threshold=float(payload.get("inference_threshold", 0.60)),
                hedge_goal_predicate=(
                    dict(payload["hedge_goal_predicate"])
                    if isinstance(payload.get("hedge_goal_predicate"), Mapping)
                    else None
                ),
                now_ms=now_ms,
            )

            recommended_plan_preview = None
            goal_intent_text = str(payload.get("goal_intent", "") or "").strip()
            comp_family = str(payload.get("composition_family", "") or "").strip()
            side_policy = str(payload.get("side_effect_policy", "") or "").strip()
            if (
                belief.recommended_goal_predicate is not None
                and goal_intent_text
                and comp_family
                and side_policy
                and self._cognition_semantic_composition_activation is not None
            ):
                begin_context = getattr(self._host, "begin_fresh_cognition_applicability_context", None)
                if callable(begin_context):
                    ctx = begin_context()
                    if ctx is not None and getattr(ctx, "goal_id", ""):
                        raw_perm = payload.get("permitted_ids")
                        perm_tuple = (
                            tuple(str(x).strip() for x in raw_perm if str(x).strip())
                            if isinstance(raw_perm, (list, tuple))
                            else None
                        )
                        exp_scores: dict[str, dict[str, Any]] = {}
                        ap2_recs = (
                            self._practice_episode_service.store.snapshot().records
                            if self._practice_episode_service is not None and hasattr(self._practice_episode_service, "store")
                            else ()
                        )
                        sm_getter = getattr(self._host, "strategy_memory_snapshot", None)
                        sm_snap = sm_getter() if callable(sm_getter) else None
                        if ap2_recs or (isinstance(sm_snap, Mapping) and sm_snap.get("episodes")):
                            from automation_studio.practice_learning_feedback import (
                                extract_scene_context_features,
                                project_capability_experience_scores,
                            )

                            exp_scores = dict(
                                project_capability_experience_scores(
                                    practice_episodes=ap2_recs,
                                    strategy_memory_snapshot=sm_snap if isinstance(sm_snap, Mapping) else None,
                                    goal_intent=goal_intent_text,
                                    current_context_features=extract_scene_context_features(scene_state),
                                    current_belief_posteriors=belief.posteriors,
                                    now_ms=now_ms,
                                ).get("scores")
                                or {}
                            )
                        planned = self._cognition_semantic_composition_activation.activate(
                            scene_state=scene_state,
                            product_context=ctx,
                            goal_ref=str(ctx.goal_id),
                            goal_predicate=dict(belief.recommended_goal_predicate),
                            goal_intent=goal_intent_text,
                            composition_family=comp_family,
                            side_effect_policy=side_policy,
                            permitted_ids=perm_tuple,
                            experience_scores=exp_scores,
                            stepwise=True,
                        )
                        pdict = dict(planned.proposal or {})
                        recommended_plan_preview = {
                            "activated": bool(planned.activated),
                            "reason": str(planned.reason or ""),
                            "steps": [
                                {
                                    "capability_id": str(s.get("capability_id", "")),
                                    "revision": str(s.get("revision", "")),
                                    "establishes_scene_path": str(s.get("establishes_scene_path", "")),
                                }
                                for s in (pdict.get("planned_route") or pdict.get("steps") or ())
                                if isinstance(s, Mapping)
                            ],
                        }

            return {
                "schema": "cognition_belief_evaluation_v0_1",
                "ok": True,
                "posteriors": dict(belief.posteriors),
                "eliminated_ids": list(belief.eliminated_ids),
                "leading_hypothesis_id": belief.leading_hypothesis_id,
                "leading_confidence": float(belief.leading_confidence),
                "entropy_bits": float(belief.entropy_bits),
                "recommended_action_kind": belief.recommended_action_kind,
                "recommended_question_id": belief.recommended_question_id,
                "recommended_goal_predicate": (
                    dict(belief.recommended_goal_predicate)
                    if isinstance(belief.recommended_goal_predicate, Mapping)
                    else None
                ),
                "information_gains": dict(belief.information_gains),
                "observed_facts": dict(belief.observed_facts),
                "inferred_facts": {
                    k: {"value": val, "confidence": float(conf), "source_kind": "inferred"}
                    for k, (val, conf) in belief.inferred_facts.items()
                },
                "recommended_plan_preview": recommended_plan_preview,
                "read_only": True,
                "automatic_execution": False,
                "execution_authority": False,
                "real_input": False,
            }

        if operation == CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT:
            _strict_keys(payload, allowed=set())
            if self._cognition_semantic_composition_activation is None:
                raise RuntimeError("COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_UNAVAILABLE")
            if self._cognition_semantic_composition_final_admission is None:
                raise RuntimeError("COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_UNAVAILABLE")
            claim = self._cognition_semantic_composition_activation.claim_latest_proposal()
            if not claim.claimed or claim.envelope is None:
                return {
                    "schema": "cognition_semantic_composition_admit_control_v0_1",
                    "ok": True,
                    "admitted": False,
                    "materialized": False,
                    "reason": claim.reason,
                    "automatic_submission": False,
                    "execution_authority": False,
                    "runtime_plan_authority": False,
                    "runner_authority": False,
                    "input_authority": False,
                    "capture_authority": False,
                }
            envelope = claim.envelope
            try:
                observed = self._host.observe_environment_fresh_once()
                scene_state = dict(observed.scene_state or {}) if observed.ok else {}
                if not scene_state:
                    raise RuntimeError(f"COGNITION_SEMANTIC_ADMISSION_FRESH_SCENE_UNAVAILABLE:{observed.reason}")
                product_context = self._host.current_cognition_applicability_context()
                safe_id = "".join(ch if ch.isalnum() or ch in "-_ ." else "_" for ch in envelope.proposal.proposal_id).replace(" ", "_")[:96] or "semantic_composition"
                target = (
                    self._state_dir
                    / "cognition_semantic_composition_admissions"
                    / f"{safe_id}.{uuid.uuid4().hex[:12]}.blueprint_v2.json"
                )
                result = self._cognition_semantic_composition_final_admission.admit_and_materialize(
                    envelope=envelope,
                    current_scene_state=scene_state,
                    current_applicability_context=product_context,
                    target_path=target,
                    now_ms=int(self._now_ms()),
                )
                if result.retire_candidate:
                    self._cognition_semantic_composition_activation.retire_latest_proposal(
                        proposal_id=envelope.proposal.proposal_id,
                        claim_token=claim.claim_token,
                    )
                else:
                    self._cognition_semantic_composition_activation.release_latest_proposal_claim(claim.claim_token)
                payload_out = result.to_dict()
                payload_out["next_product_operation"] = CONTROL_SUBMIT_SAVED_BLUEPRINT if result.materialized else ""
                payload_out["automatic_run_submission"] = False
                goal_ref = str(getattr(envelope.proposal, "goal_ref", "") or "")
                proposal_id = str(getattr(envelope.proposal, "proposal_id", "") or "")
                capability_refs = tuple(
                    _activity_safe_ref("capability", str(getattr(step, "capability_id", "") or ""))
                    for step in tuple(getattr(envelope.proposal, "steps", ()) or ())
                    if str(getattr(step, "capability_id", "") or "")
                )
                semantic_source_refs = list(capability_refs)
                saved_hash = ""
                if result.materialized:
                    saved_path = str(payload_out.get("saved_blueprint_path", "") or target)
                    try:
                        saved_hash = file_sha256(saved_path)
                    except Exception:
                        saved_hash = _activity_safe_hash({"saved_blueprint_path": saved_path})
                    semantic_source_refs.append(_activity_safe_ref("blueprint", saved_hash))
                    self._activity_append(
                        event_key=f"blueprint-materialized:semantic:{saved_hash}",
                        event_type=EVENT_BLUEPRINT_MATERIALIZED,
                        subject_ref=_activity_safe_ref("blueprint", saved_hash),
                        subject_hash=saved_hash,
                        parent_refs=((_activity_safe_ref("goal", goal_ref),) if goal_ref else ()),
                        source_refs=capability_refs,
                        outcome="MATERIALIZED",
                        authority_class=AUTHORITY_PRODUCT_REQUEST,
                    )
                self._activity_append(
                    event_key=f"semantic-admission:{proposal_id or _activity_safe_hash(payload_out)}:{_activity_safe_hash(payload_out)}",
                    event_type=EVENT_SEMANTIC_ADMISSION,
                    subject_ref=_activity_safe_ref("proposal", proposal_id or goal_ref),
                    subject_revision=str(payload_out.get("arbitration_revision", "") or ""),
                    subject_hash=(saved_hash if saved_hash else _activity_safe_hash(payload_out)),
                    parent_refs=((_activity_safe_ref("goal", goal_ref),) if goal_ref else ()),
                    source_refs=tuple(semantic_source_refs),
                    outcome=("ADMITTED" if bool(payload_out.get("admitted", False)) else str(payload_out.get("reason", "REJECTED") or "REJECTED")),
                    authority_class=AUTHORITY_PRODUCT_REQUEST,
                )
                return payload_out
            except Exception:
                self._cognition_semantic_composition_activation.release_latest_proposal_claim(claim.claim_token)
                raise

        if operation == CONTROL_COGNITION_CANDIDATE_ADMIT:
            _strict_keys(payload, allowed=set())
            if self._cognition_activation_ingress is None:
                raise RuntimeError("COGNITION_ACTIVATION_INGRESS_UNAVAILABLE")
            if self._cognition_candidate_final_admission is None:
                raise RuntimeError("COGNITION_CANDIDATE_FINAL_ADMISSION_UNAVAILABLE")
            envelope = self._cognition_activation_ingress.latest_ra1_candidate_envelope()
            if envelope is None:
                return self._cognition_candidate_final_admission.admit(
                    envelope=None,
                    current_scene_state={},
                    current_applicability_context=None,
                    target_path=self._state_dir / "cognition_candidate_admissions" / "unused.blueprint_v2.json",
                    now_ms=int(self._now_ms()),
                ).to_dict()
            # Fresh observation remains owned by the existing Resident Host.  The
            # admission bridge receives only the detached SceneState and never gains
            # Capture/FrameLease authority.
            observed = self._host.observe_environment_fresh_once()
            scene_state = dict(observed.scene_state or {}) if observed.ok else {}
            if not scene_state:
                raise RuntimeError(f"COGNITION_CANDIDATE_FRESH_SCENE_UNAVAILABLE:{observed.reason}")
            safe_id = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in envelope.intent_candidate.intent_candidate_id)[:96] or "candidate"
            target = (
                self._state_dir
                / "cognition_candidate_admissions"
                / f"{safe_id}.{uuid.uuid4().hex[:12]}.blueprint_v2.json"
            )
            result = self._cognition_candidate_final_admission.admit(
                envelope=envelope,
                current_scene_state=scene_state,
                current_applicability_context=self._host.current_cognition_applicability_context(),
                target_path=target,
                now_ms=int(self._now_ms()),
            )
            payload_out = result.to_dict()
            payload_out["explicit_submit_required"] = True
            payload_out["next_product_operation"] = CONTROL_SUBMIT_SAVED_BLUEPRINT if result.admitted else ""
            payload_out["automatic_run_submission"] = False
            return payload_out

        if operation == CONTROL_COGNITION_CANDIDATE_ACTIVATE:
            _strict_keys(
                payload,
                allowed={"intent_candidate_id", "source_run_id", "run", "request_id"},
                required={"intent_candidate_id", "source_run_id"},
            )
            if self._cognition_activation_ingress is None:
                raise RuntimeError("COGNITION_ACTIVATION_INGRESS_UNAVAILABLE")
            if self._cognition_candidate_final_admission is None:
                raise RuntimeError("COGNITION_CANDIDATE_FINAL_ADMISSION_UNAVAILABLE")
            expected_candidate_id = str(payload.get("intent_candidate_id", "") or "").strip()
            expected_source_run_id = str(payload.get("source_run_id", "") or "").strip()
            if not expected_candidate_id or not expected_source_run_id:
                raise ValueError("intent_candidate_id and source_run_id must be non-empty strings")

            claim = self._cognition_activation_ingress.claim_latest_ra1_candidate(
                intent_candidate_id=expected_candidate_id,
                source_run_id=expected_source_run_id,
            )
            if not claim.claimed:
                envelope = claim.envelope
                actual_candidate_id = (
                    str(envelope.intent_candidate.intent_candidate_id or "").strip()
                    if envelope is not None
                    else ""
                )
                actual_source_run_id = (
                    str(envelope.source_run_id or "").strip()
                    if envelope is not None
                    else ""
                )
                return {
                    "ok": True,
                    "submitted": False,
                    "reason": claim.reason,
                    "intent_candidate_id": actual_candidate_id or expected_candidate_id,
                    "source_run_id": actual_source_run_id or expected_source_run_id,
                    "expected_intent_candidate_id": expected_candidate_id,
                    "expected_source_run_id": expected_source_run_id,
                    "explicit_activation": True,
                    "automatic_activation": False,
                    "existing_request_inbox_only": True,
                    "candidate_claimed": False,
                    "direct_runtimeplan_authority": False,
                    "direct_runner_authority": False,
                    "direct_input_authority": False,
                }
            envelope = claim.envelope
            if envelope is None:
                raise RuntimeError("COGNITION_CANDIDATE_CLAIM_ENVELOPE_MISSING")
            actual_candidate_id = str(envelope.intent_candidate.intent_candidate_id or "").strip()
            actual_source_run_id = str(envelope.source_run_id or "").strip()
            claim_token = str(claim.claim_token or "").strip()
            claim_committed = False
            try:
                # Activation re-runs final admission against one fresh host-owned
                # SceneState and one host-owned applicability context.  A prior
                # admission preview is never execution authority and cannot be replayed.
                observed = self._host.observe_environment_fresh_once()
                scene_state = dict(observed.scene_state or {}) if observed.ok else {}
                if not scene_state:
                    raise RuntimeError(f"COGNITION_CANDIDATE_FRESH_SCENE_UNAVAILABLE:{observed.reason}")
                current_applicability_context = self._host.current_cognition_applicability_context()
                safe_id = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in actual_candidate_id)[:96] or "candidate"
                target = (
                    self._state_dir
                    / "cognition_candidate_activations"
                    / f"{safe_id}.{uuid.uuid4().hex[:12]}.blueprint_v2.json"
                )
                admission = self._cognition_candidate_final_admission.admit(
                    envelope=envelope,
                    current_scene_state=scene_state,
                    current_applicability_context=current_applicability_context,
                    target_path=target,
                    now_ms=int(self._now_ms()),
                )
                admission_payload = admission.to_dict()
                if not admission.admitted:
                    return {
                        "ok": bool(admission_payload.get("ok", False)),
                        "submitted": False,
                        "reason": "COGNITION_CANDIDATE_FINAL_ADMISSION_REJECTED",
                        "intent_candidate_id": actual_candidate_id,
                        "source_run_id": actual_source_run_id,
                        "admission": admission_payload,
                        "explicit_activation": True,
                        "automatic_activation": False,
                        "existing_request_inbox_only": True,
                        "candidate_claimed": True,
                        "direct_runtimeplan_authority": False,
                        "direct_runner_authority": False,
                        "direct_input_authority": False,
                    }

                run_options = _run_options(payload.get("run"))
                submission = self._inbox.submit(
                    ResidentRunSavedBlueprintRequest(
                        project_path=str(admission.saved_blueprint_path),
                        run=run_options,
                        request_id=str(payload.get("request_id", "") or ""),
                    )
                )
                submission_payload = submission.to_dict()
                accepted = bool(submission.accepted)
                retired = False
                unresolved_work = {
                    "terminalized": False,
                    "reason": "COGNITION_RECOVERY_UNRESOLVED_WORK_NOT_TERMINALIZED",
                    "execution_authority": False,
                    "automatic_resume": False,
                }
                if accepted:
                    retired = bool(
                        self._cognition_activation_ingress.commit_ra1_candidate_activation_claim(
                            claim_token=claim_token,
                            intent_candidate_id=actual_candidate_id,
                            source_run_id=actual_source_run_id,
                        )
                    )
                    claim_committed = True
                    if retired:
                        try:
                            unresolved_work = self._host.resolve_cognition_recovery_unresolved_work(
                                source_run_id=actual_source_run_id,
                                intent_candidate_id=actual_candidate_id,
                            )
                        except Exception as exc:
                            # Submission has already been accepted by the existing
                            # product inbox and cannot be rolled back here.  A failed
                            # CC1 terminal write is therefore reported but never retried
                            # automatically and never changes execution authority.
                            unresolved_work = {
                                "terminalized": False,
                                "reason": f"COGNITION_RECOVERY_UNRESOLVED_WORK_TERMINALIZE_FAILED:{type(exc).__name__}:{exc}",
                                "execution_authority": False,
                                "automatic_resume": False,
                            }
                return {
                    "ok": bool(accepted),
                    "submitted": bool(accepted),
                    "reason": (
                        "COGNITION_CANDIDATE_PRODUCT_SUBMISSION_ACCEPTED"
                        if accepted
                        else "COGNITION_CANDIDATE_PRODUCT_SUBMISSION_REJECTED"
                    ),
                    "intent_candidate_id": actual_candidate_id,
                    "source_run_id": actual_source_run_id,
                    "admission": admission_payload,
                    "submission": submission_payload,
                    "candidate_retired": bool(retired),
                    "unresolved_work": dict(unresolved_work),
                    "unresolved_work_terminalized": bool(unresolved_work.get("terminalized", False)),
                    "candidate_claimed": True,
                    "explicit_activation": True,
                    "automatic_activation": False,
                    "existing_request_inbox_only": True,
                    "canonical_product_path_only": True,
                    "direct_runtimeplan_authority": False,
                    "direct_runner_authority": False,
                    "direct_input_authority": False,
                    "direct_capture_authority": False,
                }
            finally:
                if not claim_committed:
                    self._cognition_activation_ingress.release_ra1_candidate_activation_claim(
                        claim_token=claim_token,
                        intent_candidate_id=actual_candidate_id,
                        source_run_id=actual_source_run_id,
                    )

        if operation == CONTROL_TASK_CONTINUITY:
            _strict_keys(payload, allowed={"task_id", "project_path", "goal_ref", "goal_revision"})
            return self._host.task_continuity_snapshot(**payload)

        if operation == CONTROL_UNRESOLVED_WORK_CURRENT:
            _strict_keys(payload, allowed=set())
            result = self._host.unresolved_work_snapshot()
            result["execution_authority"] = False
            result["automatic_resume"] = False
            return result

        if operation == CONTROL_UNRESOLVED_WORK_PREPARE:
            _strict_keys(payload, allowed={"work_id"}, required={"work_id"})
            work_id = str(payload.get("work_id", "") or "").strip()
            if not work_id:
                raise ValueError("work_id must be a non-empty string")
            return self._host.prepare_unresolved_work_continuation(work_id)

        if operation == CONTROL_UNRESOLVED_WORK_RESUME:
            _strict_keys(
                payload,
                allowed={"work_id", "confidence_threshold", "semantic_terms"},
                required={"work_id"},
            )
            if self._ra2_observation_activation is None:
                raise RuntimeError("RA2_BOUNDED_OBSERVATION_ACTIVATION_UNAVAILABLE")
            work_id = str(payload.get("work_id", "") or "").strip()
            if not work_id:
                raise ValueError("work_id must be a non-empty string")

            # CC1 restart discovery never resumes an old request/run.  This explicit
            # operation asks CC1 for a fresh continuation proposal and only accepts
            # the route whose durable authority says Resident itself may perform one
            # new bounded request.  USER_DECISION work (including RA1 recovery after
            # restart and suspended RA2) remains stopped and must not be converted
            # into an automatic cognition or execution retry.
            proposal = dict(self._host.prepare_unresolved_work_continuation(work_id) or {})
            if (
                str(proposal.get("required_next_actor", "") or "").strip() != "RESIDENT"
                or str(proposal.get("allowed_resume_route", "") or "").strip() != "FRESH_RESIDENT_REQUEST"
            ):
                return {
                    "ok": False,
                    "resumed": False,
                    "reason": "UNRESOLVED_WORK_EXPLICIT_USER_DECISION_REQUIRED",
                    "work_id": work_id,
                    "continuation": proposal,
                    "explicit_resume": True,
                    "fresh_request_created": False,
                    "fresh_observation_performed": False,
                    "old_request_resumed": False,
                    "old_run_resumed": False,
                    "old_cognitive_state_restored": False,
                    "automatic_resume": False,
                    "execution_authority": False,
                }

            # Current RA2 product ingress uses a typed root request identity:
            # ``ra2.product:<goal_ref>:<subject_ref>``.  We intentionally derive the
            # subject from durable CC1 metadata rather than letting the caller invent
            # a replacement subject during restart continuation.  Unknown/legacy
            # metadata fails closed and can still be handled by a new ordinary
            # cognition request outside this continuation path.
            goal_ref = str(proposal.get("goal_ref", "") or "").strip()
            root_request_id = str(proposal.get("root_request_id", "") or "").strip()
            prefix = f"ra2.product:{goal_ref}:" if goal_ref else ""
            subject_ref = (
                root_request_id[len(prefix):].strip()
                if prefix and root_request_id.startswith(prefix)
                else ""
            )
            if not goal_ref or not subject_ref:
                return {
                    "ok": False,
                    "resumed": False,
                    "reason": "UNRESOLVED_WORK_FRESH_CONTINUATION_CONTEXT_UNAVAILABLE",
                    "work_id": work_id,
                    "continuation": proposal,
                    "explicit_resume": True,
                    "fresh_request_created": False,
                    "fresh_observation_performed": False,
                    "old_request_resumed": False,
                    "old_run_resumed": False,
                    "old_cognitive_state_restored": False,
                    "automatic_resume": False,
                    "execution_authority": False,
                }

            raw_terms = payload.get("semantic_terms", [])
            if not isinstance(raw_terms, (list, tuple)) or any(not isinstance(item, str) for item in raw_terms):
                raise ValueError("semantic_terms must be an array of strings")

            # Force one CURRENT Resident-owned observation before the brand-new RA2
            # activation.  The existing cognition_ambiguity path consumes this exact
            # observation budget and creates a new CognitiveState; it cannot restore
            # the pre-restart SceneState/CognitiveState and cannot recursively observe.
            fresh = self._dispatch(
                CONTROL_COGNITION_AMBIGUITY,
                {
                    "goal_ref": goal_ref,
                    "subject_ref": subject_ref,
                    "confidence_threshold": float(payload.get("confidence_threshold", 0.70) or 0.70),
                    "semantic_terms": list(raw_terms),
                    "refresh_observation": True,
                },
            )
            return {
                "ok": bool(fresh.get("ok", False)),
                "resumed": True,
                "reason": "UNRESOLVED_WORK_FRESH_BOUNDED_CONTINUATION_ACTIVATED",
                "work_id": work_id,
                "continuation": proposal,
                "fresh_activation": fresh,
                "explicit_resume": True,
                "fresh_request_created": True,
                "fresh_observation_performed": True,
                "old_request_resumed": False,
                "old_run_resumed": False,
                "old_cognitive_state_restored": False,
                "old_scene_state_restored": False,
                "automatic_resume": False,
                "automatic_retry": False,
                "execution_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "capture_authority": False,
            }

        if operation == CONTROL_CONTEXT_CURRENT:
            _strict_keys(payload, allowed={"refresh_observation"})
            if self._context_service is None:
                raise RuntimeError("RESIDENT_CONTEXT_SERVICE_UNAVAILABLE")
            return self._context_service.current(
                refresh_observation=bool(payload.get("refresh_observation", False))
            )

        if operation == CONTROL_CONTEXT_RECENT:
            _strict_keys(payload, allowed={"limit", "since_ms"})
            if self._context_service is None:
                raise RuntimeError("RESIDENT_CONTEXT_SERVICE_UNAVAILABLE")
            return self._context_service.recent(
                limit=max(1, min(300, int(payload.get("limit", 30) or 30))),
                since_ms=max(0, int(payload.get("since_ms", 0) or 0)),
            )

        if operation == CONTROL_ATTENTION_BEGIN:
            _strict_keys(payload, allowed={"reason", "focus", "duration_ms"}, required={"reason"})
            if self._context_service is None:
                raise RuntimeError("RESIDENT_CONTEXT_SERVICE_UNAVAILABLE")
            session = self._context_service.begin_attention(
                reason=str(payload["reason"]),
                focus=str(payload.get("focus", "") or ""),
                duration_ms=int(payload.get("duration_ms", 60000) or 60000),
            )
            return {"session": session.to_dict(), "context": self._context_service.current(refresh_observation=False)}

        if operation == CONTROL_ATTENTION_END:
            _strict_keys(payload, allowed={"reason"})
            if self._context_service is None:
                raise RuntimeError("RESIDENT_CONTEXT_SERVICE_UNAVAILABLE")
            session = self._context_service.end_attention(
                reason=str(payload.get("reason", "attention_complete") or "attention_complete")
            )
            return {"ended": session is not None, "session": session.to_dict() if session is not None else {}}

        if operation == CONTROL_VISUAL_CURRENT:
            _strict_keys(payload, allowed={"refresh_observation"})
            if self._visual_context_service is None:
                raise RuntimeError("RESIDENT_VISUAL_CONTEXT_SERVICE_UNAVAILABLE")
            return self._visual_context_service.materialize_current(
                refresh_observation=bool(payload.get("refresh_observation", True))
            )

        if operation == CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE:
            _strict_keys(payload, allowed={"consumer_id", "continuous_fps", "duration_s", "session_duration_s", "renew"}, required={"consumer_id"})
            if "renew" in payload:
                if payload["renew"] is not True or "continuous_fps" in payload or "session_duration_s" in payload:
                    raise ValueError("CONTINUOUS_VISUAL_RENEWAL_FIELDS_INVALID")
                return self._host.renew_authoritative_visual_frames(str(payload["consumer_id"]),
                    duration_s=payload.get("duration_s", 120))
            if "session_duration_s" in payload and "continuous_fps" not in payload:
                raise ValueError("CONTINUOUS_VISUAL_SESSION_REQUIRES_DEMAND")
            if "continuous_fps" in payload:
                return self._host.subscribe_authoritative_visual_frames(
                    str(payload.get("consumer_id", "") or ""),
                    continuous_fps=payload["continuous_fps"], duration_s=payload.get("duration_s", 60.0),
                    session_duration_s=payload.get("session_duration_s"),
                )
            return self._host.subscribe_authoritative_visual_frames(
                str(payload.get("consumer_id", "") or "")
            )

        if operation == CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT:
            _strict_keys(payload, allowed=set())
            return self._host.authoritative_visual_projection_snapshot()

        if operation == CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT:
            _strict_keys(payload, allowed=set())
            return self._host.authoritative_visual_overlay_snapshot()

        if operation == CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT:
            _strict_keys(payload, allowed=set())
            return self._host.authoritative_visual_demand_snapshot()

        if operation == CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE:
            _strict_keys(payload, allowed=set())
            return self._host.pause_resident_perception_for_visual_demand()

        if operation == CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME:
            _strict_keys(payload, allowed=set())
            return self._host.resume_resident_perception_for_visual_demand()

        if operation == CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE:
            _strict_keys(payload, allowed={"consumer_id"}, required={"consumer_id"})
            return self._host.unsubscribe_authoritative_visual_frames(
                str(payload.get("consumer_id", "") or "")
            )

        if operation == CONTROL_LEARNING_MANUAL_BEGIN:
            _strict_keys(
                payload,
                allowed={
                    "session_id", "target_hwnd", "target_process_id", "target_process_executable",
                    "window_binding_ref", "demonstration_intent", "purpose", "policy_id",
                },
                required={"session_id", "target_hwnd"},
            )
            if self._learning_session_service is None:
                raise RuntimeError("LEARNING_SESSION_SERVICE_UNAVAILABLE")
            target_hwnd = int(payload.get("target_hwnd", 0) or 0)
            target_process_id = int(payload.get("target_process_id", 0) or 0)
            target_process_executable = str(payload.get("target_process_executable", "") or "")
            if (target_process_id <= 0 or not target_process_executable) and self._foreground_context_service is not None:
                foreground = self._foreground_context_service.snapshot(refresh=True)
                candidates = [foreground.get("current"), foreground.get("target")]
                for candidate in candidates:
                    if isinstance(candidate, Mapping) and int(candidate.get("hwnd", 0) or 0) == target_hwnd:
                        if target_process_id <= 0:
                            target_process_id = int(candidate.get("process_id", 0) or 0)
                        if not target_process_executable:
                            target_process_executable = str(candidate.get("process_executable", "") or "")
                        break
            target = LearningTargetIdentity(
                hwnd=target_hwnd,
                process_id=max(0, target_process_id),
                process_executable=target_process_executable,
                window_binding_ref=str(payload.get("window_binding_ref", "") or ""),
            )
            result = self._learning_session_service.begin_manual(
                session_id=str(payload.get("session_id", "") or ""),
                target=target,
                demonstration_intent=str(payload.get("demonstration_intent", "") or ""),
                purpose=str(payload.get("purpose", LEARNING_PURPOSE_PRODUCT) or LEARNING_PURPOSE_PRODUCT),
                policy_id=str(payload.get("policy_id", "learning.manual.default") or "learning.manual.default"),
            )
            if self._learning_orchestration_service is not None:
                self._learning_orchestration_service.reconcile_once()
                result = dict(result)
                result["orchestration"] = self._learning_orchestration_service.status(refresh_learning=False)
            return result

        if operation == CONTROL_LEARNING_AMBIENT_BEGIN:
            _strict_keys(
                payload,
                allowed={
                    "session_id", "allowed_process_executables", "excluded_process_executables",
                    "excluded_scope_tags", "idle_threshold_ms", "purpose", "policy_id",
                },
                required={"session_id", "allowed_process_executables"},
            )
            if self._learning_session_service is None:
                raise RuntimeError("LEARNING_SESSION_SERVICE_UNAVAILABLE")
            allowed_apps = payload.get("allowed_process_executables", [])
            excluded_apps = payload.get("excluded_process_executables", [])
            excluded_tags = payload.get("excluded_scope_tags", [])
            if not isinstance(allowed_apps, list) or not isinstance(excluded_apps, list) or not isinstance(excluded_tags, list):
                raise ValueError("LEARNING_SESSION_SCOPE_LISTS_REQUIRED")
            result = self._learning_session_service.begin_ambient(
                session_id=str(payload.get("session_id", "") or ""),
                allowed_process_executables=[str(x) for x in allowed_apps],
                excluded_process_executables=[str(x) for x in excluded_apps],
                excluded_scope_tags=[str(x) for x in excluded_tags],
                idle_threshold_ms=int(payload.get("idle_threshold_ms", DEFAULT_AMBIENT_IDLE_THRESHOLD_MS) or DEFAULT_AMBIENT_IDLE_THRESHOLD_MS),
                purpose=str(payload.get("purpose", LEARNING_PURPOSE_PRODUCT) or LEARNING_PURPOSE_PRODUCT),
                policy_id=str(payload.get("policy_id", "learning.ambient.default") or "learning.ambient.default"),
            )
            if self._learning_orchestration_service is not None:
                self._learning_orchestration_service.reconcile_once()
                result = dict(result)
                result["orchestration"] = self._learning_orchestration_service.status(refresh_learning=False)
            return result

        if operation == CONTROL_LEARNING_STATUS:
            _strict_keys(payload, allowed={"refresh"})
            if self._learning_session_service is None:
                raise RuntimeError("LEARNING_SESSION_SERVICE_UNAVAILABLE")
            result = self._learning_session_service.status(refresh=bool(payload.get("refresh", True)))
            if self._learning_orchestration_service is not None:
                result = dict(result)
                result["orchestration"] = self._learning_orchestration_service.status(refresh_learning=False)
            if self._learning_evidence_projection_service is not None:
                result = dict(result)
                result["projection"] = self._learning_evidence_projection_service.status()
            if self._ambient_learning_consolidation_service is not None:
                result = dict(result)
                result["ambient_consolidation"] = self._ambient_learning_consolidation_service.status()
            return result

        if operation == CONTROL_LEARNING_PROJECTION_STATUS:
            _strict_keys(payload, allowed=set())
            if self._learning_evidence_projection_service is None:
                raise RuntimeError("RESIDENT_LEARNING_EVIDENCE_PROJECTION_UNAVAILABLE")
            return self._learning_evidence_projection_service.status()

        if operation == CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS:
            _strict_keys(payload, allowed=set())
            if self._ambient_learning_consolidation_service is None:
                raise RuntimeError("RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_UNAVAILABLE")
            return self._ambient_learning_consolidation_service.status()

        if operation == CONTROL_LEARNING_STOP:
            _strict_keys(payload, allowed={"reason"})
            if self._learning_session_service is None:
                raise RuntimeError("LEARNING_SESSION_SERVICE_UNAVAILABLE")
            reason = str(payload.get("reason", "explicit_stop") or "explicit_stop")
            orchestration = (
                self._learning_orchestration_service.prepare_learning_stop(reason=reason)
                if self._learning_orchestration_service is not None else {}
            )
            result = self._learning_session_service.stop(reason=reason)
            if self._learning_orchestration_service is not None:
                self._learning_orchestration_service.reconcile_once()
                result = dict(result)
                result["orchestration_stop"] = orchestration
                result["orchestration"] = self._learning_orchestration_service.status(refresh_learning=False)
            if self._learning_evidence_projection_service is not None:
                result = dict(result)
                result["projection"] = self._learning_evidence_projection_service.status()
            if self._ambient_learning_consolidation_service is not None:
                result = dict(result)
                result["ambient_consolidation"] = self._ambient_learning_consolidation_service.status()
            return result

        if operation == CONTROL_FOREGROUND_CONTEXT:
            _strict_keys(payload, allowed={"refresh"})
            if self._foreground_context_service is None:
                raise RuntimeError("RESIDENT_FOREGROUND_CONTEXT_SERVICE_UNAVAILABLE")
            return self._foreground_context_service.snapshot(refresh=bool(payload.get("refresh", True)))

        if operation == CONTROL_GROUNDING_REVIEW_STATUS:
            _strict_keys(payload, allowed=set())
            if self._grounding_review_ingress_service is None:
                raise RuntimeError("RESIDENT_GROUNDING_REVIEW_INGRESS_UNAVAILABLE")
            manual = self._grounding_review_ingress_service.status()
            ambient_service = self._ambient_grounding_review_bridge_service
            if ambient_service is None:
                return manual
            ambient = ambient_service.status()
            return {
                "schema": "resident_unified_grounding_review_status_v0_1",
                "manual_hd9a": manual,
                "ambient_ls4": ambient,
                "pending_request_count": int(manual.get("pending_request_count", 0)) + int(ambient.get("pending_request_count", 0)),
                "completed_request_count": int(manual.get("completed_request_count", 0)) + int(ambient.get("completed_request_count", 0)),
                "manual_json_edit_required": False,
                "ambient_pattern_rewritten_as_hd9a": False,
                "human_review_surface_unified": True,
                "semantic_inference_performed": False,
                "runner_authority": False,
                "input_authority": False,
            }

        if operation == CONTROL_GROUNDING_REVIEW_PENDING:
            _strict_keys(payload, allowed={"limit"})
            if self._grounding_review_ingress_service is None:
                raise RuntimeError("RESIDENT_GROUNDING_REVIEW_INGRESS_UNAVAILABLE")
            limit = max(1, min(100, int(payload.get("limit", 20) or 20)))
            # Pull the full bounded per-source projection before applying the
            # caller's unified limit.  Hotfix2 sorted the merged rows newest-first,
            # but asking each FIFO source for only ``limit`` rows could still drop
            # a fresh request before the merge when that source already had more
            # than ``limit`` unresolved reviews.  Each source service caps this
            # read at 100, so this remains a bounded read-only projection.
            source_projection_limit = 100
            manual = self._grounding_review_ingress_service.pending(limit=source_projection_limit)
            ambient_service = self._ambient_grounding_review_bridge_service
            if ambient_service is None:
                manual_items = list(manual.get("pending_requests", []) or [])
                manual_items.sort(
                    key=lambda item: (int(item.get("created_at_ms", 0)), str(item.get("request_id", ""))),
                    reverse=True,
                )
                result = dict(manual)
                result["pending_requests"] = manual_items[:limit]
                result["returned_request_count"] = min(len(manual_items), limit)
                return result
            ambient = ambient_service.pending(limit=source_projection_limit)
            combined = []
            for item in list(manual.get("pending_requests", []) or []):
                entry = dict(item)
                entry.setdefault("review_source_kind", "manual_hd9a_stable_recurrence_core")
                combined.append(entry)
            for item in list(ambient.get("pending_requests", []) or []):
                combined.append(dict(item))
            # Normal-user learning workflow consumes a bounded projection of this
            # unified queue.  Return the freshest durable review requests first so
            # a newly-created Human Demonstration or Ambient subject cannot be
            # hidden behind older unresolved backlog merely because the caller uses
            # a small limit (LWX uses 20).  This changes presentation ordering only;
            # it does not mutate, approve, reject, infer, or retry any review.
            combined.sort(
                key=lambda item: (int(item.get("created_at_ms", 0)), str(item.get("request_id", ""))),
                reverse=True,
            )
            return {
                "schema": "resident_unified_grounding_review_pending_v0_1",
                "pending_requests": combined[:limit],
                "pending_request_count": int(manual.get("pending_request_count", 0)) + int(ambient.get("pending_request_count", 0)),
                "returned_request_count": min(len(combined), limit),
                "human_review_surface_unified": True,
                "manual_json_edit_required": False,
                "ambient_pattern_rewritten_as_hd9a": False,
                "semantic_inference_performed": False,
            }

        if operation == CONTROL_GROUNDING_REVIEW_SUBMIT:
            _strict_keys(
                payload,
                allowed={
                    "request_id",
                    "stable_recurrence_core_candidate_id",
                    "review_disposition",
                    "human_semantic_label",
                    "human_transition_description",
                    "human_before_state_description",
                    "human_after_state_description",
                    "human_notes",
                },
                required={"request_id", "stable_recurrence_core_candidate_id", "review_disposition"},
            )
            if self._grounding_review_ingress_service is None:
                raise RuntimeError("RESIDENT_GROUNDING_REVIEW_INGRESS_UNAVAILABLE")
            request_id = str(payload["request_id"])
            common = {
                "review_disposition": str(payload["review_disposition"]),
                "human_semantic_label": str(payload.get("human_semantic_label", "") or ""),
                "human_transition_description": str(payload.get("human_transition_description", "") or ""),
                "human_before_state_description": str(payload.get("human_before_state_description", "") or ""),
                "human_after_state_description": str(payload.get("human_after_state_description", "") or ""),
                "human_notes": str(payload.get("human_notes", "") or ""),
            }
            if request_id.startswith("gr2.ambient.request."):
                if self._ambient_grounding_review_bridge_service is None:
                    raise RuntimeError("RESIDENT_AMBIENT_GROUNDING_REVIEW_BRIDGE_UNAVAILABLE")
                result = self._ambient_grounding_review_bridge_service.submit_decision(
                    request_id=request_id,
                    review_subject_id=str(payload["stable_recurrence_core_candidate_id"]),
                    **common,
                )
            else:
                result = self._grounding_review_ingress_service.submit_decision(
                    request_id=request_id,
                    stable_recurrence_core_candidate_id=str(payload["stable_recurrence_core_candidate_id"]),
                    **common,
                )
            self._activity_append(
                event_key=f"human-review:grounding:{request_id}:{_activity_safe_hash(result)}",
                event_type=EVENT_HUMAN_REVIEW_COMMITTED,
                subject_ref=_activity_safe_ref("review-request", request_id),
                parent_refs=(_activity_safe_ref("candidate", str(payload["stable_recurrence_core_candidate_id"])),),
                source_refs=(),
                outcome=str(payload["review_disposition"]),
                authority_class=AUTHORITY_EXPLICIT_HUMAN_REVIEW,
            )
            return result

        if operation == CONTROL_GROUNDING_REVIEW_RECEIPT:
            _strict_keys(payload, allowed={"request_id"}, required={"request_id"})
            if self._grounding_review_ingress_service is None:
                raise RuntimeError("RESIDENT_GROUNDING_REVIEW_INGRESS_UNAVAILABLE")
            request_id = str(payload["request_id"])
            if request_id.startswith("gr2.ambient.request."):
                if self._ambient_grounding_review_bridge_service is None:
                    raise RuntimeError("RESIDENT_AMBIENT_GROUNDING_REVIEW_BRIDGE_UNAVAILABLE")
                return self._ambient_grounding_review_bridge_service.receipt(request_id)
            return self._grounding_review_ingress_service.receipt(request_id)

        if operation == CONTROL_REGISTER_AUX_SURFACE:
            _strict_keys(payload, allowed={"surface_id", "hwnd", "process_id", "role"}, required={"surface_id", "hwnd"})
            if self._foreground_context_service is None:
                raise RuntimeError("RESIDENT_FOREGROUND_CONTEXT_SERVICE_UNAVAILABLE")
            return {"surface": self._foreground_context_service.register_auxiliary_surface(
                surface_id=str(payload.get("surface_id", "") or ""),
                hwnd=int(payload.get("hwnd", 0) or 0),
                process_id=int(payload.get("process_id", 0) or 0),
                role=str(payload.get("role", "") or ""),
            )}

        if operation == CONTROL_UNREGISTER_AUX_SURFACE:
            _strict_keys(payload, allowed={"surface_id"}, required={"surface_id"})
            if self._foreground_context_service is None:
                raise RuntimeError("RESIDENT_FOREGROUND_CONTEXT_SERVICE_UNAVAILABLE")
            return {"unregistered": self._foreground_context_service.unregister_auxiliary_surface(str(payload.get("surface_id", "") or ""))}

        if operation == CONTROL_CONSULTATION_CONTEXT:
            _strict_keys(
                payload,
                allowed={"user_text", "recent_limit", "include_visual", "refresh_visual"},
            )
            if self._visual_context_service is None:
                raise RuntimeError("RESIDENT_VISUAL_CONTEXT_SERVICE_UNAVAILABLE")
            return self._visual_context_service.consultation_context(
                user_text=str(payload.get("user_text", "") or ""),
                recent_limit=int(payload.get("recent_limit", 6) or 6),
                include_visual=bool(payload.get("include_visual", True)),
                refresh_visual=bool(payload.get("refresh_visual", True)),
            )

        if operation == CONTROL_CONSULTATION_HEALTH:
            _strict_keys(payload, allowed=set())
            if self._consultation_service is None:
                raise RuntimeError("RESIDENT_CONSULTATION_SERVICE_UNAVAILABLE")
            return self._consultation_service.health()

        if operation == CONTROL_CONSULTATION_MODEL_CATALOG:
            _strict_keys(payload, allowed={"provider_id", "force_refresh"})
            if self._consultation_service is None:
                raise RuntimeError("RESIDENT_CONSULTATION_SERVICE_UNAVAILABLE")
            return self._consultation_service.model_catalog(
                provider_id=str(payload.get("provider_id", "") or ""),
                force_refresh=bool(payload.get("force_refresh", False)),
            )

        if operation == CONTROL_CONSULTATION_CANCEL:
            _strict_keys(payload, allowed={"reason"})
            if self._consultation_service is None:
                raise RuntimeError("RESIDENT_CONSULTATION_SERVICE_UNAVAILABLE")
            return self._consultation_service.cancel_active(
                reason=str(payload.get("reason", "user_cancelled") or "user_cancelled")
            )

        if operation == CONTROL_EXTERNAL_AGENT_HANDOFF:
            _strict_keys(
                payload,
                allowed={"request_id", "provider_id", "capability_id", "goal_text", "locale", "context", "constraints", "timeout_ms"},
                required={"request_id", "provider_id", "capability_id", "goal_text", "locale"},
            )
            if self._external_integration_host is None:
                raise RuntimeError("RESIDENT_EXTERNAL_INTEGRATION_UNAVAILABLE")
            request = ExternalAgentCollaborationRequest.from_dict(payload)
            return collaborate_external_agent(self._external_integration_host, request).to_dict()

        if operation == CONTROL_EXTERNAL_AGENT_DIALOGUE_START:
            _strict_keys(
                payload,
                allowed={"request_id", "provider_id", "capability_id", "goal_text", "locale", "context", "constraints", "timeout_ms"},
                required={"request_id", "provider_id", "capability_id", "goal_text", "locale"},
            )
            if self._external_agent_dialogue_service is None:
                raise RuntimeError("RESIDENT_EXTERNAL_AGENT_DIALOGUE_UNAVAILABLE")
            request = ExternalAgentDialogueStartRequest.from_dict(payload)
            return self._external_agent_dialogue_service.start(request).to_dict()

        if operation == CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY:
            _strict_keys(
                payload,
                allowed={"dialogue_id", "reply_request_id", "followup_context", "timeout_ms"},
                required={"dialogue_id", "reply_request_id", "followup_context"},
            )
            if self._external_agent_dialogue_service is None:
                raise RuntimeError("RESIDENT_EXTERNAL_AGENT_DIALOGUE_UNAVAILABLE")
            request = ExternalAgentDialogueReplyRequest.from_dict(payload)
            return self._external_agent_dialogue_service.reply(request).to_dict()

        if operation == CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_EVIDENCE:
            _strict_keys(
                payload,
                allowed={"dialogue_id", "reply_request_id", "capability_ids", "recent_limit", "timeout_ms"},
                required={"dialogue_id", "reply_request_id"},
            )
            if self._external_agent_evidence_mediator is None:
                raise RuntimeError("RESIDENT_EXTERNAL_AGENT_EVIDENCE_MEDIATION_UNAVAILABLE")
            request = ExternalAgentEvidenceMediationRequest.from_dict(payload)
            return self._external_agent_evidence_mediator.mediate(request).to_dict()

        if operation == CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_VISUAL_EVIDENCE:
            _strict_keys(
                payload,
                allowed={"dialogue_id", "reply_request_id", "capability_ids", "refresh_observation", "timeout_ms"},
                required={"dialogue_id", "reply_request_id"},
            )
            if self._external_agent_visual_evidence_mediator is None:
                raise RuntimeError("RESIDENT_EXTERNAL_AGENT_VISUAL_EVIDENCE_MEDIATION_UNAVAILABLE")
            request = ExternalAgentVisualEvidenceMediationRequest.from_dict(payload)
            return self._external_agent_visual_evidence_mediator.mediate(request).to_dict()

        if operation == CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES:
            _strict_keys(payload, allowed=set())
            if self._external_agent_dialogue_service is None:
                raise RuntimeError("RESIDENT_EXTERNAL_AGENT_DIALOGUE_UNAVAILABLE")
            pending = self._external_agent_dialogue_service.pending()
            return {
                "count": len(pending),
                "dialogues": pending,
                "automatic_followup": False,
                "pending_execution_queue": False,
            }

        if operation == CONTROL_CONSULT:
            _strict_keys(
                payload,
                allowed={"user_text", "locale", "conversation_history", "provider_id", "model_id", "timeout_ms", "recent_limit"},
                required={"user_text"},
            )
            if self._consultation_service is None:
                raise RuntimeError("RESIDENT_CONSULTATION_SERVICE_UNAVAILABLE")
            history = payload.get("conversation_history", [])
            if not isinstance(history, list):
                raise ValueError("conversation_history must be an array")
            return self._consultation_service.consult(
                user_text=str(payload.get("user_text", "") or ""),
                locale=str(payload.get("locale", "zh-CN") or "zh-CN"),
                conversation_history=history,
                provider_id=str(payload.get("provider_id", "") or ""),
                model_id=str(payload.get("model_id", "") or ""),
                timeout_ms=int(payload.get("timeout_ms", 90000) or 90000),
                recent_limit=int(payload.get("recent_limit", 6) or 6),
            )

        if operation == CONTROL_KOYORI_CHAT_OBSERVE:
            _strict_keys(payload, allowed={"conversation_session_guard","user_observation_request","observation_guard",
                                         "confirmed","window_lease","cancelled"}, required={"confirmed"})
            if self._conversation_activation_service is None or self._consultation_service is None:
                raise RuntimeError("CONVERSATION_OBSERVATION_OWNER_UNAVAILABLE")
            confirmed = payload["confirmed"]
            sources = [key for key in ("conversation_session_guard", "user_observation_request", "observation_guard") if key in payload]
            if len(sources) != 1:
                raise ValueError("C3_OBSERVATION_SOURCE_REQUIRED")
            if sources[0] == "user_observation_request":
                if confirmed is not False or "window_lease" in payload or "cancelled" in payload:
                    raise ValueError("C3_USER_OBSERVATION_PREVIEW_REQUIRED")
                request = _as_mapping(payload["user_observation_request"], name="user_observation_request")
                _strict_keys(request, allowed={"session_id", "revision", "user_scope_id", "diagnose_visual_input"}, required={"session_id", "revision"})
                guard = self._conversation_activation_service.request_user_observation(**request)
            else:
                guard = _as_mapping(payload[sources[0]], name=sources[0])
                fields = ({"source", "request_id", "owner_id", "session_id", "revision", "user_scope_id", "created_at_ms", "expires_at_ms"}
                          if sources[0] == "observation_guard" else {"session_id", "revision", "request_id", "user_scope_id"})
                _strict_keys(guard, allowed=fields | ({"diagnose_visual_input"} if sources[0] == "observation_guard" else set()), required=fields)
                if sources[0] == "observation_guard" and guard["source"] != "EXPLICIT_USER":
                    raise ValueError("C3_USER_OBSERVATION_SOURCE_INVALID")
            def observe(**args):
                if payload.get("cancelled") is True:
                    return {"cancelled":True,"execution_authority":False,"input_authority":False}
                if not confirmed:
                    lease = self._host.resolve_window_target_lease("primary")
                    policy = getattr(self._host, "observation_capture_policy", None)
                    return {"ready":True,"window_lease":lease.to_dict(),"title":lease.current_title,
                            "capture_policy":policy() if callable(policy) else {},
                            "execution_authority":False,"input_authority":False}
                from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
                if self._device_health_admission_provider is None:
                    raise RuntimeError("HEALTH_OWNER_UNAVAILABLE")
                health = self._device_health_admission_provider(workload="model_materialization",device="cuda")
                if health.get("admitted") is not True:
                    raise RuntimeError(str(health.get("reason") or "HEALTH_NOT_ADMITTED"))
                lease = ResolvedRuntimeWindowLease.from_dict(_as_mapping(payload.get("window_lease"),name="window_lease"))
                self._host.validate_window_target_lease(lease)
                expected_policy = args.get("expected_capture_policy")
                if expected_policy:
                    prior_check = args["admission_check"]
                    def check_policy():
                        prior_check()
                        actual = self._host.observation_capture_policy()
                        if actual != expected_policy:
                            raise RuntimeError("CONVERSATION_CAPTURE_POLICY_CHANGED")
                    args["admission_check"] = check_policy
                    check_policy()
                try:
                    result = self._consultation_service.consult(**args, conversation_history=[], window_lease=lease)
                except (ValueError, RuntimeError) as exc:
                    from automation_studio.conversation_session import failure_code
                    raise ValueError(failure_code(str(exc).rsplit(": ",1)[-1])) from None
                self._host.validate_window_target_lease(lease)
                return result
            result = self._conversation_activation_service.with_observation_handoff(
                guard,confirmed=confirmed,callback=observe,cancelled=payload.get("cancelled",False),
                window_lease=payload.get("window_lease"))
            return {**result, "conversation_request_id":guard["request_id"],
                    "conversation_session_id":guard["session_id"], "conversation_revision":guard["revision"],
                    "observation_source":"EXPLICIT_USER" if guard.get("source") == "EXPLICIT_USER" else "MODEL",
                    **({"observation_guard":dict(guard)} if guard.get("source") == "EXPLICIT_USER" else {})}

        if operation == CONTROL_KOYORI_CHAT_HEALTH:
            _strict_keys(payload, allowed=set())
            if self._conversation_activation_service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            return self._conversation_activation_service.health()

        if operation == CONTROL_KOYORI_CHAT_MODEL_CATALOG:
            _strict_keys(payload, allowed=set())
            if self._conversation_activation_service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            return self._conversation_activation_service.model_catalog()

        if operation in {CONTROL_KOYORI_CHAT_RESIDENT_MODELS, CONTROL_KOYORI_CHAT_RELEASE_MODEL}:
            service = self._conversation_activation_service
            if service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            if operation == CONTROL_KOYORI_CHAT_RESIDENT_MODELS:
                _strict_keys(payload, allowed=set())
                return {**service.resident_models(), "product_occupancy":self._model_release_occupancy()}
            _strict_keys(payload, allowed={"model_id", "confirmed"}, required={"model_id", "confirmed"})
            return service.release_resident_model(model_id=payload["model_id"], confirmed=payload["confirmed"],
                preflight=self._require_model_release_idle)

        if operation == CONTROL_KOYORI_CHAT_MODEL_SELECT:
            _strict_keys(payload, allowed={"provider_id", "model_id", "confirmed"},
                         required={"provider_id", "model_id", "confirmed"})
            if self._conversation_activation_service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            return self._conversation_activation_service.select_model(
                provider_id=str(payload["provider_id"]), model_id=str(payload["model_id"]),
                confirmed=payload["confirmed"],
            )

        if operation == CONTROL_KOYORI_CHAT_SESSION_DECIDE:
            _strict_keys(payload, allowed={"user_scope_id","session_id","expected_revision","request_id","proposal_ref","confirmed"},
                         required={"session_id","expected_revision","request_id","proposal_ref","confirmed"})
            if self._conversation_activation_service is None:
                raise RuntimeError("C2_SESSION_OWNER_UNAVAILABLE")
            return self._conversation_activation_service.session_decide(**payload)

        if operation == CONTROL_KOYORI_CHAT_SESSION_HISTORY:
            _strict_keys(payload, allowed={"user_scope_id", "session_id", "before_sequence"}, required={"session_id"})
            if self._conversation_activation_service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            return self._conversation_activation_service.session_history(
                user_scope_id=str(payload.get("user_scope_id", "local_owner")), session_id=str(payload["session_id"]),
                before_sequence=payload.get("before_sequence"))

        if operation in {CONTROL_KOYORI_CHAT_SESSION_OPEN, CONTROL_KOYORI_CHAT_SESSION_RESET}:
            service = self._conversation_activation_service
            if service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            if operation == CONTROL_KOYORI_CHAT_SESSION_OPEN:
                _strict_keys(payload, allowed={"user_scope_id"})
                reader = getattr(service, "session_open", None)
                return reader(user_scope_id=str(payload.get("user_scope_id", "local_owner"))) if callable(reader) else {
                    "supported": False, "available": True, "durable": False}
            _strict_keys(payload, allowed={"user_scope_id", "session_id", "expected_revision", "confirmed", "clear_token"}, required={"confirmed"})
            return service.session_reset(user_scope_id=str(payload.get("user_scope_id", "local_owner")),
                session_id=str(payload.get("session_id", "")), expected_revision=payload.get("expected_revision", 0),
                confirmed=payload["confirmed"], clear_token=str(payload.get("clear_token", "")))

        if operation == CONTROL_KOYORI_CHAT:
            _strict_keys(
                payload,
                allowed={"user_text", "conversation_history", "user_scope_id", "session_id", "expected_revision", "client_turn_id", "retry_request_id", "capture_item_diagnostics", "legacy_item_contract"},
                required={"user_text"},
            )
            if self._conversation_activation_service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            history = payload.get("conversation_history", [])
            if not isinstance(history, list):
                raise ValueError("conversation_history must be an array")
            result = self._conversation_activation_service.chat(
                user_text=str(payload.get("user_text", "") or ""),
                conversation_history=history,
                **({"capture_item_diagnostics":payload["capture_item_diagnostics"]} if "capture_item_diagnostics" in payload else {}),
                **({"legacy_item_contract":payload["legacy_item_contract"]} if "legacy_item_contract" in payload else {}),
                **({"client_turn_id": str(payload.get("client_turn_id", "")), "retry_request_id": str(payload.get("retry_request_id", ""))}
                   if "client_turn_id" in payload or "retry_request_id" in payload else {}),
                user_scope_id=str(payload.get("user_scope_id", "local_owner") or "local_owner"),
                **({"session_id": payload.get("session_id"), "expected_revision": payload.get("expected_revision")}
                   if "session_id" in payload or "expected_revision" in payload else {}),
            )
            return result.to_dict()

        if operation == CONTROL_KOYORI_CHAT_CANCEL:
            _strict_keys(payload, allowed={"reason"})
            if self._conversation_activation_service is None:
                raise RuntimeError("RESIDENT_KOYORI_CHAT_SERVICE_UNAVAILABLE")
            return self._conversation_activation_service.cancel_active(
                reason=str(payload.get("reason", "") or "resident_conversation_user_stop"),
            )

        if operation == CONTROL_RESIDENT_BRAIN_PROPOSAL:
            _strict_keys(payload, allowed={"action", "goal_summary", "provider_id", "model_id", "cloud_consent", "session_id", "include_scene", "allow_observation", "prepare_action", "request_id", "blueprint_sha256", "execution_approved", "live_input"})
            if self._resident_brain_proposal_provider is None:
                raise RuntimeError("RESIDENT_BRAIN_PROPOSAL_UNAVAILABLE")
            return self._resident_brain_proposal_provider(**payload)

        if operation == CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT:
            _strict_keys(payload, allowed={"after_sequence"})
            if self._resident_brain_interaction_snapshot_provider is None:
                raise RuntimeError("RESIDENT_BRAIN_INTERACTION_SNAPSHOT_UNAVAILABLE")
            return self._resident_brain_interaction_snapshot_provider(
                after_sequence=int(payload.get("after_sequence", 0) or 0),
            )

        if operation == CONTROL_RESIDENT_BRAIN_USER_REPLY:
            _strict_keys(
                payload,
                allowed={"session_id", "work_ref", "event_id", "reply_text"},
                required={"session_id", "work_ref", "event_id", "reply_text"},
            )
            if self._resident_brain_user_reply_provider is None:
                raise RuntimeError("RESIDENT_BRAIN_USER_REPLY_UNAVAILABLE")
            return self._resident_brain_user_reply_provider(
                session_id=str(payload["session_id"]),
                work_ref=str(payload["work_ref"]),
                event_id=str(payload["event_id"]),
                reply_text=str(payload["reply_text"]),
            )

        if operation == CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW:
            _strict_keys(
                payload,
                allowed={
                    "session_id",
                    "work_ref",
                    "event_id",
                    "decision",
                    "target_kind",
                    "review_text",
                    "user_scope_id",
                },
                required={"session_id", "work_ref", "event_id", "decision"},
            )
            if self._resident_brain_memory_review_provider is None:
                raise RuntimeError("RESIDENT_BRAIN_MEMORY_REVIEW_UNAVAILABLE")
            return self._resident_brain_memory_review_provider(
                session_id=str(payload["session_id"]),
                work_ref=str(payload["work_ref"]),
                event_id=str(payload["event_id"]),
                decision=str(payload["decision"]),
                target_kind=str(payload.get("target_kind", "") or ""),
                review_text=str(payload.get("review_text", "") or ""),
                user_scope_id=str(payload.get("user_scope_id", "local_owner") or "local_owner"),
            )

        if operation == CONTROL_SHUTDOWN:
            _strict_keys(payload, allowed={"reason"})
            reason = str(payload.get("reason", "") or "resident_local_control_shutdown")
            self._request_process_stop(reason)
            return {"shutdown_requested": True, "reason": reason}

        raise ValueError(f"unsupported operation: {operation}")


class ResidentLocalControlClient:
    """Thin client that reads the live endpoint sidecar and sends one typed request."""

    def __init__(
        self,
        state_dir: str | Path,
        *,
        timeout_s: float = DEFAULT_CLIENT_TIMEOUT_S,
        max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
    ) -> None:
        self.state_dir = Path(state_dir).expanduser().resolve(strict=False)
        self.endpoint_path = self.state_dir / RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME
        self.timeout_s = max(0.1, float(timeout_s))
        self.max_message_bytes = max(4096, int(max_message_bytes))

    def endpoint(self) -> dict[str, Any]:
        payload = _read_json_mapping(self.endpoint_path)
        if payload is None:
            raise RuntimeError(f"{CONTROL_ENDPOINT_UNAVAILABLE}: {self.endpoint_path}")
        if payload.get("schema") != RESIDENT_LOCAL_CONTROL_ENDPOINT_SCHEMA:
            raise RuntimeError(f"{CONTROL_ENDPOINT_UNAVAILABLE}: endpoint schema mismatch")
        if payload.get("host") != "127.0.0.1":
            raise RuntimeError(f"{CONTROL_ENDPOINT_UNAVAILABLE}: endpoint is not loopback")
        return payload

    @observe_background_work("resident_control.client.request_total")
    def request(
        self,
        operation: str,
        payload: Mapping[str, Any] | None = None,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        with background_work.span("resident_control.client.endpoint"):
            endpoint = self.endpoint()
        rid = str(request_id or f"resident.control.{uuid.uuid4().hex}")
        request = {
            "schema": RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
            "request_id": rid,
            "token": str(endpoint["token"]),
            "operation": str(operation),
            "payload": dict(payload or {}),
        }
        encoded = (json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(encoded) > self.max_message_bytes:
            raise ValueError(CONTROL_REQUEST_TOO_LARGE)
        label = str(operation) if operation in RESIDENT_LOCAL_CONTROL_OPERATIONS else "other"
        with background_work.span("resident_control.client." + label + ".connect"):
            conn = socket.create_connection((str(endpoint["host"]), int(endpoint["port"])), timeout=self.timeout_s)
        with conn:
            conn.settimeout(self.timeout_s)
            with background_work.span("resident_control.client." + label + ".send"):
                conn.sendall(encoded)
            buffer = bytearray()
            with background_work.span("resident_control.client." + label + ".recv"):
                while len(buffer) <= self.max_message_bytes:
                    chunk = conn.recv(min(65536, self.max_message_bytes + 1 - len(buffer)))
                    if not chunk:
                        break
                    buffer.extend(chunk)
                    if b"\n" in chunk:
                        break
        if len(buffer) > self.max_message_bytes:
            raise RuntimeError(CONTROL_RESPONSE_TOO_LARGE)
        raw = bytes(buffer).split(b"\n", 1)[0]
        try:
            with background_work.span("resident_control.client.decode"):
                response = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"invalid control response: {exc}") from exc
        if not isinstance(response, Mapping):
            raise RuntimeError("invalid control response type")
        return dict(response)


def request_active_resident_run_command(
    state_dir: str | Path,
    *,
    command: str,
    reason: str = "",
    timeout_s: float = 1.5,
) -> dict[str, Any]:
    """Route one frontend safety command to the existing active Resident run.

    This is a typed client convenience only. It discovers the current
    active_run_id through the existing read-only state projection and then
    calls the already-existing run_command control operation. It owns no
    Runner, RuntimePlan, Input or run-selection authority.
    """

    normalized = str(command or "").strip().lower()
    if normalized not in RUN_COMMANDS:
        raise ValueError(f"command must be one of {sorted(RUN_COMMANDS)}")

    client = ResidentLocalControlClient(state_dir, timeout_s=timeout_s)
    projection_response = client.request(CONTROL_STATE_PROJECTION)
    if projection_response.get("ok") is not True:
        raw_result = projection_response.get("result", {})
        projection_result = dict(raw_result) if isinstance(raw_result, Mapping) else {}
        return {
            "ok": False,
            "active_run_found": False,
            "command": normalized,
            "reason": str(
                projection_response.get("reason", "STATE_PROJECTION_FAILED")
                or "STATE_PROJECTION_FAILED"
            ),
            "detail": str(projection_result.get("detail", "") or ""),
            "frontend_safety_route_only": True,
            "direct_runner_authority": False,
            "direct_input_authority": False,
        }

    projection = projection_response.get("result", {})
    projection = dict(projection) if isinstance(projection, Mapping) else {}
    active_run_id = str(projection.get("active_run_id", "") or "").strip()
    if not active_run_id:
        return {
            "ok": True,
            "active_run_found": False,
            "command": normalized,
            "reason": "NO_ACTIVE_RESIDENT_RUN",
            "frontend_safety_route_only": True,
            "direct_runner_authority": False,
            "direct_input_authority": False,
        }

    command_response = client.request(
        CONTROL_RUN_COMMAND,
        {
            "run_id": active_run_id,
            "command": normalized,
            "reason": str(reason or "frontend runtime safety control"),
        },
    )
    raw_result = command_response.get("result", {})
    result = dict(raw_result) if isinstance(raw_result, Mapping) else {}
    transport_ok = bool(command_response.get("ok") is True)
    accepted = bool(result.get("accepted", False))
    return {
        "ok": bool(transport_ok and accepted),
        "active_run_found": True,
        "active_run_id": active_run_id,
        "command": normalized,
        "reason": str(
            result.get("reason", "")
            or command_response.get(
                "reason",
                "CONTROL_OK" if transport_ok else "RUN_COMMAND_FAILED",
            )
            or ""
        ),
        "result": result,
        "frontend_safety_route_only": True,
        "direct_runner_authority": False,
        "direct_input_authority": False,
    }


__all__ = [
    "AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT",
    "RESIDENT_LOCAL_CONTROL_SCHEMA",
    "RESIDENT_LOCAL_CONTROL_CONTRACT",
    "RESIDENT_LOCAL_CONTROL_ENDPOINT_SCHEMA",
    "RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA",
    "RESIDENT_LOCAL_CONTROL_RESPONSE_SCHEMA",
    "RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME",
    "CONTROL_HEALTH",
    "CONTROL_ACTIVITY_LEDGER_STATUS",
    "CONTROL_ACTIVITY_LEDGER_RECENT",
    "CONTROL_ACTIVITY_LEDGER_QUERY",
    "CONTROL_PRACTICE_PERMISSION_STATUS",
    "CONTROL_BODY_PROPRIOCEPTION",
    "CONTROL_DEVICE_HEALTH_ADMISSION",
    "CONTROL_PRACTICE_PERMISSION_PROFILES",
    "CONTROL_PRACTICE_PERMISSION_UPSERT",
    "CONTROL_PRACTICE_PERMISSION_SET_ENABLED",
    "CONTROL_PRACTICE_PERMISSION_EVALUATE",
    "CONTROL_PRACTICE_SESSION_STATUS",
    "CONTROL_PRACTICE_TASK_AGENDA_START",
    "CONTROL_PRACTICE_TASK_AGENDA_STATUS",
    "CONTROL_PRACTICE_TASK_AGENDA_STOP",
    "CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER",
    "CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP",
    "CONTROL_PRACTICE_TASK_AGENDA_CONFIRM",
    "CONTROL_PRACTICE_SESSION_START",
    "CONTROL_PRACTICE_SESSION_PAUSE",
    "CONTROL_PRACTICE_SESSION_RESUME",
    "CONTROL_PRACTICE_SESSION_TAKEOVER",
    "CONTROL_PRACTICE_SESSION_CANCEL",
    "CONTROL_PRACTICE_SESSION_EMERGENCY_STOP",
    "CONTROL_PRACTICE_EPISODE_STATUS",
    "CONTROL_PRACTICE_EPISODE_RECENT",
    "CONTROL_PRACTICE_EPISODE_QUERY",
    "CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS",
    "CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT",
    "CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY",
    "CONTROL_STATE_PROJECTION",
    "CONTROL_SUBMIT_SAVED_BLUEPRINT",
    "CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL",
    "CONTROL_REQUEST_SNAPSHOT",
    "CONTROL_RECENT_REQUESTS",
    "CONTROL_PENDING_CLARIFICATIONS",
    "CONTROL_REPLY_CLARIFICATION",
    "CONTROL_PENDING_RESOLUTION_ESCALATIONS",
    "CONTROL_RUN_SNAPSHOT",
    "CONTROL_COMPLETED_RUN_SUMMARIES",
    "CONTROL_RUN_COMMAND",
    "CONTROL_ENVIRONMENT_SNAPSHOT",
    "CONTROL_OBSERVE_ONCE",
    "CONTROL_OBSERVE_FRESH_ONCE",
    "CONTROL_OBSERVE_ONCE_WITH_VISUAL",
    "CONTROL_CONFIGURE_OBSERVATION",
    "CONTROL_WINDOW_TARGET_SNAPSHOT",
    "CONTROL_WINDOW_TARGET_PROFILES",
    "CONTROL_WINDOW_TARGET_BIND_SELECTED",
    "CONTROL_WINDOW_TARGET_BIND_PROFILE",
    "CONTROL_WINDOW_TARGET_RERESOLVE",
    "CONTROL_WINDOW_TARGET_UNBIND",
    "CONTROL_WINDOW_TARGET_RESOLVE_LEASE",
    "CONTROL_WINDOW_TARGET_VALIDATE_LEASE",
    "CONTROL_CONTEXT_CURRENT",
    "CONTROL_CONTEXT_RECENT",
    "CONTROL_ATTENTION_BEGIN",
    "CONTROL_ATTENTION_END",
    "CONTROL_VISUAL_CURRENT",
    "CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE",
    "CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT",
    "CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT",
    "CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME",
    "CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE",
    "CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT",
    "CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE",
    "CONTROL_CONSULTATION_CONTEXT",
    "CONTROL_CONSULT",
    "CONTROL_CONSULTATION_HEALTH",
    "CONTROL_CONSULTATION_MODEL_CATALOG",
    "CONTROL_CONSULTATION_CANCEL",
    "CONTROL_KOYORI_CHAT",
    "CONTROL_KOYORI_CHAT_HEALTH",
    "CONTROL_KOYORI_CHAT_CANCEL",
    "CONTROL_KOYORI_CHAT_MODEL_CATALOG",
    "CONTROL_KOYORI_CHAT_MODEL_SELECT",
    "CONTROL_KOYORI_CHAT_RESIDENT_MODELS",
    "CONTROL_KOYORI_CHAT_RELEASE_MODEL",
    "CONTROL_KOYORI_CHAT_SESSION_OPEN",
    "CONTROL_KOYORI_CHAT_SESSION_RESET",
    "CONTROL_KOYORI_CHAT_SESSION_HISTORY",
    "CONTROL_KOYORI_CHAT_SESSION_DECIDE",
    "CONTROL_KOYORI_CHAT_OBSERVE",
    "CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT",
    "CONTROL_RESIDENT_BRAIN_PROPOSAL",
    "CONTROL_RESIDENT_BRAIN_USER_REPLY",
    "CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW",
    "CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION_STATUS",
    "CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION",
    "CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATUS",
    "CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SNAPSHOT",
    "CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SUBMIT",
    "CONTROL_TEACHING_CLASSROOM_PROJECTION",
    "CONTROL_TEACHING_TURN_STATUS",
    "CONTROL_TEACHING_TURN_SNAPSHOT",
    "CONTROL_TEACHING_TURN_ADMIT",
    "CONTROL_TEACHING_CONVERSATION_STATUS",
    "CONTROL_TEACHING_CONVERSATION_PREVIEW",
    "CONTROL_TEACHING_CONVERSATION_TURN",
    "CONTROL_TEACHING_CONVERSATION_CANCEL",
    "CONTROL_TEACHING_ACTUATION_CONTEXT_STATUS",
    "CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT",
    "CONTROL_TEACHING_ACTUATION_CONTEXT_BIND",
    "CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR",
    "CONTROL_TEACHING_TURN_DISPATCH_STATUS",
    "CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT",
    "CONTROL_TEACHING_TURN_DISPATCH",
    "CONTROL_COGNITION_AMBIGUITY",
    "CONTROL_COGNITION_CANDIDATE_ADMIT",
    "CONTROL_COGNITION_CANDIDATE_ACTIVATE",
    "CONTROL_COGNITION_SEMANTIC_COMPOSITION",
    "CONTROL_UNRESOLVED_WORK_CURRENT",
    "CONTROL_TASK_CONTINUITY",
    "CONTROL_UNRESOLVED_WORK_PREPARE",
    "CONTROL_UNRESOLVED_WORK_RESUME",
    "CONTROL_EXTERNAL_AGENT_HANDOFF",
    "CONTROL_EXTERNAL_AGENT_DIALOGUE_START",
    "CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY",
    "CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_EVIDENCE",
    "CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_VISUAL_EVIDENCE",
    "CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES",
    "CONTROL_FOREGROUND_CONTEXT",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING",
    "CONTROL_AMBIENT_REALIZATION_CANDIDATES",
    "CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT",
    "CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR",
    "CONTROL_BODY_VOCABULARY_CATALOG",
    "CONTROL_BODY_VOCABULARY_IMPORT",
    "CONTROL_BODY_VOCABULARY_REMOVE",
    "CONTROL_BODY_VOCABULARY_RESOLVE",
    "CONTROL_GAMEPLAY_IO_CATALOG",
    "CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION",
    "CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION",
    "CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION",
    "CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION",
    "CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET",
    "CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION",
    "CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST",
    "CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT",
    "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS",
    "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING",
    "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM",
    "CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM",
    "CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS",
    "CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION",
    "CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT",
    "CONTROL_LEARNED_CAPABILITY_CATALOG",
    "CONTROL_INSTALLED_SKILL_PREVIEW",
    "CONTROL_INSTALLED_SKILL_INVOKE",
    "CONTROL_REGISTER_AUX_SURFACE",
    "CONTROL_UNREGISTER_AUX_SURFACE",
    "CONTROL_SHUTDOWN",
    "CONTROL_CAPABILITIES", "CONTROL_AUTHORING_SEARCH", "CONTROL_BLUEPRINT_PREFLIGHT",
    "CONTROL_GOAL_PROVIDER_STATUS", "CONTROL_HEALTH_SUMMARY", "CONTROL_WINDOW_TARGET_CANDIDATES",
    "CONTROL_AUTHORED_SKILL_PROPOSE", "CONTROL_AUTHORED_SKILL_CANDIDATE", "CONTROL_AUTHORED_SKILL_APPROVE",
    "CONTROL_TEMPORAL_WAKE_STATUS", "CONTROL_TEMPORAL_WAKE_SCHEDULE",
    "CONTROL_TEMPORAL_WAKE_CANCEL", "CONTROL_TEMPORAL_WAKE_REASSESS",
    "CONTROL_SAFETY_STATUS", "CONTROL_RECOVER_SAFETY_QUARANTINE",
    "RESIDENT_LOCAL_CONTROL_OPERATIONS",
    "CONTROL_OK",
    "CONTROL_INVALID_REQUEST",
    "CONTROL_AUTH_FAILED",
    "CONTROL_UNKNOWN_OPERATION",
    "CONTROL_INVALID_PAYLOAD",
    "CONTROL_INTERNAL_ERROR",
    "CONTROL_ENDPOINT_UNAVAILABLE",
    "ResidentLocalControlEndpoint",
    "ResidentLocalControlResponse",
    "ResidentLocalControlServer",
    "ResidentLocalControlClient",
    "request_active_resident_run_command",
]
