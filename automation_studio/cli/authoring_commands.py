from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import (
    make_action_target_move_demo_project,
    make_action_target_point_demo_project,
    make_action_target_resource_demo_project,
    make_auto_data_link_action_target_click_demo_project,
    make_auto_data_link_recognition_target_demo_project,
    make_bound_window_watcher_template_headless_action_target_demo_project,
    make_bound_window_watcher_template_headless_action_target_safety_demo_project,
    make_capture_region_recognition_target_demo_project,
    make_color_demo_project,
    make_color_match_binding_demo_project,
    make_color_score_branch_demo_project,
    make_complex_input_keyboard_demo_project,
    make_complex_input_mouse_demo_project,
    make_condition_group_active_eval_demo_project,
    make_condition_group_expression_demo_project,
    make_condition_group_none_matched_demo_project,
    make_condition_group_recognition_score_demo_project,
    make_condition_group_target_click_demo_project,
    make_condition_group_template_cases_demo_project,
    make_condition_predicate_bool_logic_demo_project,
    make_condition_predicate_recognition_group_demo_project,
    make_condition_predicate_target_exists_demo_project,
    make_controlled_bound_window_real_click_demo_project,
    make_coordinate_target_offset_demo_project,
    make_debug_artifact_color_demo_project,
    make_debug_artifact_coordinate_target_demo_project,
    make_debug_artifact_template_demo_project,
    make_debug_preview_color_demo_project,
    make_debug_preview_coordinate_target_demo_project,
    make_debug_preview_template_demo_project,
    make_expression_demo_project,
    make_flow_sequence_data_fanout_demo_project,
    make_global_watcher_contract_demo_project,
    make_headless_color_action_target_demo_project,
    make_headless_color_action_target_miss_demo_project,
    make_headless_condition_group_action_target_demo_project,
    make_headless_condition_group_none_demo_project,
    make_headless_condition_group_priority_demo_project,
    make_headless_multi_color_action_target_demo_project,
    make_headless_multi_color_action_target_miss_demo_project,
    make_headless_multi_template_action_target_demo_project,
    make_headless_multi_template_action_target_miss_demo_project,
    make_headless_template_action_target_dry_run_demo_project,
    make_headless_template_action_target_miss_demo_project,
    make_headless_wait_any_action_target_demo_project,
    make_headless_wait_any_priority_demo_project,
    make_headless_wait_any_timeout_demo_project,
    make_headless_wait_color_action_target_demo_project,
    make_headless_wait_color_action_target_timeout_demo_project,
    make_headless_wait_multi_color_action_target_demo_project,
    make_headless_wait_multi_color_action_target_timeout_demo_project,
    make_headless_wait_multi_template_action_target_demo_project,
    make_headless_wait_multi_template_action_target_timeout_demo_project,
    make_headless_wait_template_action_target_demo_project,
    make_headless_wait_template_action_target_timeout_demo_project,
    make_logic_branch_demo_project,
    make_logic_selector_demo_project,
    make_logic_wait_until_demo_project,
    make_minimal_demo_project,
    make_monitor_wait_event_demo_project,
    make_multi_color_binding_demo_project,
    make_multi_template_match_best_score_demo_project,
    make_multi_template_match_priority_demo_project,
    make_multi_template_miss_fallback_demo_project,
    make_multi_template_target_click_demo_project,
    make_output_backend_bound_window_contract_demo_project,
    make_output_backend_dry_run_demo_project,
    make_probe_action_demo_project,
    make_recognition_target_fallback_demo_project,
    make_recognition_target_offset_demo_project,
    make_recognition_target_template_demo_project,
    make_run_report_color_success_demo_project,
    make_run_report_recognition_miss_demo_project,
    make_run_report_template_success_demo_project,
    make_state_machine_assert_failure_demo_project,
    make_state_machine_scope_demo_project,
    make_state_machine_scope_event_bus_demo_project,
    make_state_machine_scope_watcher_monitor_demo_project,
    make_strict_port_action_target_demo_project,
    make_target_space_convert_demo_project,
    make_template_match_binding_demo_project,
    make_template_match_score_branch_demo_project,
    make_timer_demo_project,
    make_variable_demo_project,
    make_wait_any_active_eval_demo_project,
    make_wait_any_timeout_demo_project,
    make_watcher_color_headless_action_target_demo_project,
    make_watcher_color_headless_action_target_miss_demo_project,
    make_watcher_color_hit_demo_project,
    make_watcher_cooldown_demo_project,
    make_watcher_multi_color_headless_action_target_demo_project,
    make_watcher_multi_color_headless_action_target_miss_demo_project,
    make_watcher_multi_template_demo_project,
    make_watcher_multi_template_headless_action_target_demo_project,
    make_watcher_multi_template_headless_action_target_miss_demo_project,
    make_watcher_multi_template_resource_input_demo_project,
    make_watcher_rearm_demo_project,
    make_watcher_report_preview_demo_project,
    make_watcher_stable_hits_demo_project,
    make_watcher_target_click_advanced_demo_project,
    make_watcher_target_click_demo_project,
    make_watcher_target_fallback_demo_project,
    make_watcher_target_offset_demo_project,
    make_watcher_target_random_demo_project,
    make_watcher_template_headless_action_target_demo_project,
    make_watcher_template_headless_action_target_miss_demo_project,
    make_watcher_template_hit_demo_project,
    make_watcher_timeout_demo_project,
    make_watcher_vision_headless_audit_demo_project,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.canonical_authoring_contract import (
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.nodes import default_registry
from automation_studio.resource_manager import print_project_bundle_result
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan, save_runtime_plan

from .command_registry import ArgumentSpec, RegisteredCommand
from .command_spec import CommandCategory, CommandSpec, RegistrationMode


def make_demo_project(kind: str):
    if kind == "controlled-bound-window-real-click":
        return make_controlled_bound_window_real_click_demo_project()
    if kind == "minimal":
        return make_minimal_demo_project()
    if kind == "probe":
        return make_probe_action_demo_project()
    if kind == "color":
        return make_color_demo_project()
    if kind == "logic-branch":
        return make_logic_branch_demo_project()
    if kind == "logic-wait-until":
        return make_logic_wait_until_demo_project()
    if kind == "logic-selector":
        return make_logic_selector_demo_project()
    if kind == "variable":
        return make_variable_demo_project()
    if kind == "timer":
        return make_timer_demo_project()
    if kind == "expression":
        return make_expression_demo_project()
    if kind == "action-target-point":
        return make_action_target_point_demo_project()
    if kind == "action-target-resource":
        return make_action_target_resource_demo_project()
    if kind == "action-target-move":
        return make_action_target_move_demo_project()
    if kind == "complex-input-mouse":
        return make_complex_input_mouse_demo_project()
    if kind == "complex-input-keyboard":
        return make_complex_input_keyboard_demo_project()
    if kind == "recognition-target-template":
        return make_recognition_target_template_demo_project()
    if kind == "recognition-target-offset":
        return make_recognition_target_offset_demo_project()
    if kind == "recognition-target-fallback":
        return make_recognition_target_fallback_demo_project()
    if kind == "template-match-binding":
        return make_template_match_binding_demo_project()
    if kind == "template-match-score-branch":
        return make_template_match_score_branch_demo_project()
    if kind == "color-match-binding":
        return make_color_match_binding_demo_project()
    if kind == "multi-color-binding":
        return make_multi_color_binding_demo_project()
    if kind == "color-score-branch":
        return make_color_score_branch_demo_project()
    if kind == "coordinate-target-offset":
        return make_coordinate_target_offset_demo_project()
    if kind == "capture-region-recognition-target":
        return make_capture_region_recognition_target_demo_project()
    if kind == "target-space-convert":
        return make_target_space_convert_demo_project()
    if kind == "debug-artifact-template":
        return make_debug_artifact_template_demo_project()
    if kind == "debug-artifact-color":
        return make_debug_artifact_color_demo_project()
    if kind == "debug-artifact-coordinate-target":
        return make_debug_artifact_coordinate_target_demo_project()
    if kind == "run-report-template-success":
        return make_run_report_template_success_demo_project()
    if kind == "run-report-color-success":
        return make_run_report_color_success_demo_project()
    if kind == "run-report-recognition-miss":
        return make_run_report_recognition_miss_demo_project()
    if kind == "debug-preview-template":
        return make_debug_preview_template_demo_project()
    if kind == "debug-preview-color":
        return make_debug_preview_color_demo_project()
    if kind == "debug-preview-coordinate-target":
        return make_debug_preview_coordinate_target_demo_project()
    if kind == "watcher-template-hit":
        return make_watcher_template_hit_demo_project()
    if kind == "watcher-color-hit":
        return make_watcher_color_hit_demo_project()
    if kind == "monitor-wait-event":
        return make_monitor_wait_event_demo_project()
    if kind == "watcher-target-click":
        return make_watcher_target_click_demo_project()
    if kind == "watcher-report-preview":
        return make_watcher_report_preview_demo_project()
    if kind == "watcher-vision-headless-audit":
        return make_watcher_vision_headless_audit_demo_project()
    if kind == "watcher-template-headless-action-target":
        return make_watcher_template_headless_action_target_demo_project()
    if kind == "detection-bus-watcher-template-publish":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Watcher Template Publish Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "watcher.template_match dual-writes legacy EventBus and DetectionBus v2; consumers remain on legacy path."
        return project
    if kind == "detection-bus-watcher-multi-template-publish":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Watcher Multi-template Publish Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "watcher.multi_template_match dual-writes legacy EventBus and DetectionBus v2 with selected-template and candidate parity; consumers remain on the legacy path."
        return project
    if kind == "detection-bus-watcher-color-publish":
        project = make_watcher_color_headless_action_target_demo_project()
        project.name = "DetectionBus Watcher Color Publish Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "watcher.color_match dual-writes its existing legacy color event and a DetectionBus v2 envelope; Monitor, ActionTarget and dry-run input remain on the legacy path."
        return project
    if kind == "detection-bus-watcher-multi-color-publish":
        project = make_watcher_multi_color_headless_action_target_demo_project()
        project.name = "DetectionBus Watcher Multi-Color Publish Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "watcher.multi_color_match dual-writes its existing legacy per-point color event and a DetectionBus v2 envelope; Monitor, ActionTarget and dry-run input remain on the legacy path."
        return project
    if kind == "detection-bus-monitor-wait-event-result-projection":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Wait-Event Read-Only Result Projection Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.wait_event shadow-claims a watcher.template_match DetectionBus event and builds a read-only candidate projection while the legacy timeout route remains authoritative."
        project.edges = [edge for edge in project.edges if edge.id != "e_watch_result_monitor"]
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.spec = "monitor.wait_event"
                node.title = "Monitor 等待事件（Legacy Timeout 权威）"
                node.params = {
                    "monitor_name": "wait_event_projection_monitor",
                    "timeout_ms": 35,
                    "interval_ms": 2,
                    "scope": "",
                    "scope_policy": "explicit_or_any",
                }
        for edge in project.edges:
            if edge.id == "e_monitor_safe":
                edge.src_port = "timeout"
        return project
    if kind == "detection-bus-monitor-wait-event-guarded-ack":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Wait-Event Guarded Ack Eligibility Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.wait_event keeps the legacy event branch authoritative while a claimed DetectionBus twin must pass read-only projection parity and a 16-criterion guarded ack eligibility gate."
        remove_nodes = {"target_from_watcher", "click_target"}
        project.nodes = [node for node in project.nodes if node.id not in remove_nodes]
        project.edges = [
            edge for edge in project.edges
            if edge.src_node not in remove_nodes and edge.dst_node not in remove_nodes
        ]
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.spec = "monitor.wait_event"
                node.title = "Monitor 等待事件（Legacy Event 权威）"
                node.params = {
                    "monitor_name": "wait_event_guarded_ack_monitor",
                    "timeout_ms": 35,
                    "interval_ms": 2,
                    "scope": "",
                    "scope_policy": "explicit_or_any",
                }
        for edge in project.edges:
            if edge.id == "e_monitor_safe":
                edge.src_port = "timeout"
            elif edge.id == "e_monitor_done":
                edge.src_port = "event"
        return project
    if kind == "detection-bus-monitor-wait-event-shadow-route-decision":
        project = make_demo_project("detection-bus-monitor-wait-event-guarded-ack")
        project.name = "DetectionBus Monitor Wait-Event Shadow Route Decision Parity Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.wait_event computes a read-only DetectionBus shadow route only after guarded ack and compares it with the authoritative legacy event/timeout edge without applying it."
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.title = "Monitor 等待事件（Legacy Route 权威）"
                node.params = dict(node.params or {})
                node.params["monitor_name"] = "wait_event_shadow_route_monitor"
        if not any(edge.id == "e_monitor_done" for edge in project.edges):
            safe_edge = next(edge for edge in project.edges if edge.id == "e_monitor_safe")
            event_edge = deepcopy(safe_edge)
            event_edge.id = "e_monitor_done"
            event_edge.src_port = "event"
            event_edge.dst_node = "log_done"
            project.edges.append(event_edge)
        return project
    if kind == "detection-bus-monitor-wait-event-shadow-route-safety":
        project = make_demo_project("detection-bus-monitor-wait-event-shadow-route-decision")
        project.name = "DetectionBus Monitor Wait-Event Shadow Route Safety Negative Matrix"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.wait_event audits missing, ambiguous, mismatched and lifecycle-drift shadow routes as a report-only fail-closed safety matrix while Legacy Monitor remains authoritative."
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.title = "Monitor 等待事件（Shadow Route Safety）"
                node.params = dict(node.params or {})
                node.params["monitor_name"] = "wait_event_shadow_route_safety_monitor"
        return project
    if kind == "detection-bus-monitor-wait-event-promotion-readiness":
        project = make_demo_project("detection-bus-monitor-wait-event-shadow-route-safety")
        project.name = "DetectionBus Monitor Wait-Event Promotion Readiness Gate"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Aggregates producer identity, dynamic query/claim, read-only projection, guarded ack, shadow-route parity and negative safety evidence into a report-only readiness gate for a future default-off controlled-route prototype."
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.title = "Monitor 等待事件（Promotion Readiness）"
                node.params = dict(node.params or {})
                node.params["monitor_name"] = "wait_event_promotion_readiness_monitor"
        return project
    if kind == "detection-bus-monitor-wait-event-controlled-route-feature-flag":
        project = make_demo_project("detection-bus-monitor-wait-event-promotion-readiness")
        project.name = "DetectionBus Monitor Wait-Event Controlled Route Feature Flag Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Allows a single parity-matched wait-event next exec selection only behind an explicit default-off readiness/test-mode/dry-run feature flag; all failures immediately fall back to Legacy Monitor routing."
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.title = "Monitor 等待事件（Controlled Route Feature Flag）"
                node.params = dict(node.params or {})
                node.params["monitor_name"] = "wait_event_controlled_route_monitor"
        return project
    if kind == "detection-bus-monitor-wait-event-controlled-route-fault-injection":
        project = make_demo_project("detection-bus-monitor-wait-event-controlled-route-feature-flag")
        project.name = "DetectionBus Monitor Wait-Event Controlled Route Rollback Fault Injection Matrix"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Injects gate-drift and commit-stage controlled-route faults; every failure clears the DetectionBus override, preserves the one-shot budget and falls back to Legacy Monitor routing."
        for node in project.nodes:
            if node.id == "monitor_poll":
                node.title = "Monitor 等待事件（Controlled Route Rollback）"
                node.params = dict(node.params or {})
                node.params["monitor_name"] = "wait_event_controlled_route_fault_monitor"
        return project
    if kind == "detection-bus-monitor-multi-template-query-claim":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Query Claim Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once queries and single-claims the linked watcher.multi_template_match DetectionBus event while legacy watcher_result remains authoritative."
        return project
    if kind == "detection-bus-monitor-multi-template-ack-legacy-accept":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Ack on Legacy Accept Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once acknowledges the claimed watcher.multi_template_match DetectionBus event only after authoritative legacy acceptance, provenance parity and selected-template identity parity."
        return project
    if kind == "detection-bus-monitor-multi-template-result-projection":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Result Projection Parity Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once builds a read-only non-authoritative DetectionBus result projection for watcher.multi_template_match and compares selected-template plus candidate metadata with the legacy watcher_result without changing routing."
        return project
    if kind == "detection-bus-monitor-multi-template-shadow-route-decision":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Shadow Route Decision Parity Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once computes a read-only DetectionBus shadow route from the multi-template result projection and compares it with the authoritative legacy Monitor route without applying it."
        return project
    if kind == "detection-bus-monitor-multi-template-shadow-route-safety":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Shadow Route Safety Negative Matrix"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once exercises the read-only multi-template DetectionBus shadow route across event, no-event, stale, scope mismatch, missing-edge and ambiguous-edge cases without applying it."
        return project
    if kind == "detection-bus-monitor-multi-template-promotion-readiness":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Promotion Readiness Gate"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Aggregates multi-template publish, query/claim, guarded ack, result projection, shadow route parity and six-case safety evidence into a controlled-promotion readiness gate without authorizing cutover."
        return project
    if kind == "detection-bus-monitor-multi-template-controlled-route-feature-flag":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Controlled Route Feature Flag Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Validates a default-off, readiness-gated, test-only multi-template DetectionBus Monitor route feature flag with immediate rollback while watcher_result and ActionTarget remain on the legacy data path."
        return project
    if kind == "detection-bus-monitor-multi-template-controlled-route-fault-injection":
        project = make_watcher_multi_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Multi-template Controlled Route Rollback Fault Injection Matrix"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Injects ack, parity, expiry, scope, graph and internal DetectionBus faults after multi-template controlled-route enablement and verifies same-run fail-closed rollback to legacy Monitor routing while preserving selected-template identity."
        return project
    if kind == "detection-bus-monitor-query-claim":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Query Claim Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once queries and single-claims DetectionBus v2 while legacy watcher_result remains authoritative."
        return project
    if kind == "detection-bus-monitor-ack-legacy-accept":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Ack on Legacy Accept Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once acknowledges its DetectionBus claim only after the authoritative legacy watcher_result consumption is accepted."
        return project
    if kind == "detection-bus-monitor-result-projection":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Result Projection Parity Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once builds a read-only non-authoritative DetectionBus result projection and compares it with the legacy watcher_result without changing routing."
        return project
    if kind == "detection-bus-monitor-shadow-route-decision":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Shadow Route Decision Parity Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "monitor.poll_once computes a read-only DetectionBus shadow route decision and compares it with the authoritative legacy Monitor route without applying it."
        return project
    if kind == "detection-bus-monitor-shadow-route-safety":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Shadow Route Safety Negative Matrix"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Runs the read-only DetectionBus Monitor shadow route through event, no-event, stale, scope-mismatch, missing-edge and ambiguous-edge safety cases while legacy routing remains authoritative."
        return project
    if kind == "detection-bus-monitor-promotion-readiness":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Shadow Route Promotion Readiness Gate"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Aggregates publish, query/claim, guarded ack, result projection, shadow route parity and six-case safety evidence into a controlled-promotion readiness gate without authorizing authoritative cutover."
        return project
    if kind == "detection-bus-monitor-controlled-route-feature-flag":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Controlled Route Feature Flag Prototype"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Validates a default-off, readiness-gated, test-only DetectionBus Monitor route feature flag with immediate rollback while watcher_result and ActionTarget remain on the legacy data path."
        return project
    if kind == "detection-bus-monitor-controlled-route-fault-injection":
        project = make_watcher_template_headless_action_target_demo_project()
        project.name = "DetectionBus Monitor Controlled Route Rollback Fault Injection Matrix"
        project.settings = dict(project.settings or {})
        project.settings["description"] = "Injects ack, parity, expiry, scope, graph and internal DetectionBus faults after controlled-route enablement and verifies fail-closed rollback to legacy Monitor routing."
        return project
    if kind == "bound-window-watcher-template-headless-action-target":
        return make_bound_window_watcher_template_headless_action_target_demo_project()
    if kind == "bound-window-watcher-template-headless-action-target-safety":
        return make_bound_window_watcher_template_headless_action_target_safety_demo_project()
    if kind == "watcher-template-headless-action-target-miss":
        return make_watcher_template_headless_action_target_miss_demo_project()
    if kind == "watcher-color-headless-action-target":
        return make_watcher_color_headless_action_target_demo_project()
    if kind == "watcher-color-headless-action-target-miss":
        return make_watcher_color_headless_action_target_miss_demo_project()
    if kind == "watcher-multi-color-headless-action-target":
        return make_watcher_multi_color_headless_action_target_demo_project()
    if kind == "watcher-multi-color-headless-action-target-miss":
        return make_watcher_multi_color_headless_action_target_miss_demo_project()
    if kind == "watcher-multi-template-headless-action-target":
        return make_watcher_multi_template_headless_action_target_demo_project()
    if kind == "watcher-multi-template-headless-action-target-miss":
        return make_watcher_multi_template_headless_action_target_miss_demo_project()
    if kind == "watcher-stable-hits":
        return make_watcher_stable_hits_demo_project()
    if kind == "watcher-timeout":
        return make_watcher_timeout_demo_project()
    if kind == "watcher-cooldown":
        return make_watcher_cooldown_demo_project()
    if kind == "watcher-rearm":
        return make_watcher_rearm_demo_project()
    if kind == "watcher-target-click-advanced":
        return make_watcher_target_click_advanced_demo_project()
    if kind == "watcher-target-offset":
        return make_watcher_target_offset_demo_project()
    if kind == "watcher-target-random":
        return make_watcher_target_random_demo_project()
    if kind == "watcher-target-fallback":
        return make_watcher_target_fallback_demo_project()
    if kind == "multi-template-match-best-score":
        return make_multi_template_match_best_score_demo_project()
    if kind == "multi-template-match-priority":
        return make_multi_template_match_priority_demo_project()
    if kind == "multi-template-target-click":
        return make_multi_template_target_click_demo_project()
    if kind == "multi-template-miss-fallback":
        return make_multi_template_miss_fallback_demo_project()
    if kind == "watcher-multi-template":
        return make_watcher_multi_template_demo_project()
    if kind == "watcher-multi-template-resource-input":
        return make_watcher_multi_template_resource_input_demo_project()
    if kind == "output-backend-dry-run":
        return make_output_backend_dry_run_demo_project()
    if kind == "output-backend-bound-window-contract":
        return make_output_backend_bound_window_contract_demo_project()
    if kind == "strict-port-action-target":
        return make_strict_port_action_target_demo_project()
    if kind == "auto-data-link-recognition-target":
        return make_auto_data_link_recognition_target_demo_project()
    if kind == "auto-data-link-action-target-click":
        return make_auto_data_link_action_target_click_demo_project()
    if kind == "flow-sequence-data-fanout":
        return make_flow_sequence_data_fanout_demo_project()
    if kind == "condition-group-expression":
        return make_condition_group_expression_demo_project()
    if kind == "condition-group-recognition-score":
        return make_condition_group_recognition_score_demo_project()
    if kind == "condition-group-template-cases":
        return make_condition_group_template_cases_demo_project()
    if kind == "condition-group-target-click":
        return make_condition_group_target_click_demo_project()
    if kind == "condition-group-none-matched":
        return make_condition_group_none_matched_demo_project()
    if kind == "condition-predicate-recognition-group":
        return make_condition_predicate_recognition_group_demo_project()
    if kind == "condition-predicate-target-exists":
        return make_condition_predicate_target_exists_demo_project()
    if kind == "condition-predicate-bool-logic":
        return make_condition_predicate_bool_logic_demo_project()
    if kind == "condition-group-active-eval":
        return make_condition_group_active_eval_demo_project()
    if kind == "wait-any-active-eval":
        return make_wait_any_active_eval_demo_project()
    if kind == "wait-any-timeout":
        return make_wait_any_timeout_demo_project()
    if kind == "state-machine-scope":
        return make_state_machine_scope_demo_project()
    if kind == "state-machine-scope-event-bus":
        return make_state_machine_scope_event_bus_demo_project()
    if kind == "state-machine-scope-watcher-monitor":
        return make_state_machine_scope_watcher_monitor_demo_project()
    if kind == "state-machine-assert-failure":
        return make_state_machine_assert_failure_demo_project()
    if kind == "headless-template-action-target-dry-run":
        return make_headless_template_action_target_dry_run_demo_project()
    if kind == "headless-template-action-target-miss":
        return make_headless_template_action_target_miss_demo_project()
    if kind == "headless-wait-template-action-target":
        return make_headless_wait_template_action_target_demo_project()
    if kind == "headless-wait-template-action-target-timeout":
        return make_headless_wait_template_action_target_timeout_demo_project()
    if kind == "headless-multi-template-action-target":
        return make_headless_multi_template_action_target_demo_project()
    if kind == "headless-multi-template-action-target-miss":
        return make_headless_multi_template_action_target_miss_demo_project()
    if kind == "headless-wait-multi-template-action-target":
        return make_headless_wait_multi_template_action_target_demo_project()
    if kind == "headless-wait-multi-template-action-target-timeout":
        return make_headless_wait_multi_template_action_target_timeout_demo_project()
    if kind == "headless-color-action-target":
        return make_headless_color_action_target_demo_project()
    if kind == "headless-color-action-target-miss":
        return make_headless_color_action_target_miss_demo_project()
    if kind == "headless-multi-color-action-target":
        return make_headless_multi_color_action_target_demo_project()
    if kind == "headless-multi-color-action-target-miss":
        return make_headless_multi_color_action_target_miss_demo_project()
    if kind == "headless-wait-color-action-target":
        return make_headless_wait_color_action_target_demo_project()
    if kind == "headless-wait-color-action-target-timeout":
        return make_headless_wait_color_action_target_timeout_demo_project()
    if kind == "headless-wait-multi-color-action-target":
        return make_headless_wait_multi_color_action_target_demo_project()
    if kind == "headless-wait-multi-color-action-target-timeout":
        return make_headless_wait_multi_color_action_target_timeout_demo_project()
    if kind == "headless-condition-group-action-target":
        return make_headless_condition_group_action_target_demo_project()
    if kind == "headless-condition-group-none":
        return make_headless_condition_group_none_demo_project()
    if kind == "headless-wait-any-action-target":
        return make_headless_wait_any_action_target_demo_project()
    if kind == "headless-wait-any-timeout":
        return make_headless_wait_any_timeout_demo_project()
    if kind == "headless-condition-group-priority":
        return make_headless_condition_group_priority_demo_project()
    if kind == "headless-wait-any-priority":
        return make_headless_wait_any_priority_demo_project()
    if kind == "global-watcher-contract":
        return make_global_watcher_contract_demo_project()
    raise ValueError(f"unknown demo kind: {kind}")


def cmd_create_demo(args: argparse.Namespace) -> int:
    project = make_demo_project(args.kind)
    save_blueprint_v2(project, args.output)
    print(f"[OK] {args.kind} demo blueprint_v2 saved: {args.output}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    registry = default_registry()
    project = load_blueprint_v2(args.project)
    result = validate_blueprint_authoring_document(
        project,
        registry,
        source_path=args.project,
    )
    for warning in result.warnings:
        print(f"[WARN] {warning}")
    for error in result.errors:
        print(f"[ERROR] {error}")
    if result.ok:
        print(f"[OK] valid blueprint_v2: {args.project}")
        return 0
    return 1


def cmd_compile(args: argparse.Namespace) -> int:
    registry = default_registry()
    project = load_blueprint_v2(args.project)
    include_call_plan = bool(getattr(args, "subblueprint_plan_only", False))
    plan = compile_blueprint_authoring_preview(
        project,
        registry,
        source_path=args.project,
        include_legacy_subblueprint_call_plan=include_call_plan,
        subblueprint_max_depth=int(getattr(args, "max_depth", 32) or 32),
    )
    save_runtime_plan(plan, args.output)
    print(f"[OK] runtime_plan saved: {args.output}")
    print(
        f"[INFO] runtime nodes={len(plan.nodes)} edges={len(plan.edges)} resources={len(plan.resources)} "
        f"watchers={len(plan.watchers)} subblueprint_calls={len(plan.subblueprint_calls)} "
        f"call_execution_enabled={plan.meta.get('subblueprint_runtime_call_plan_execution_enabled', False)}"
    )
    return 0


def cmd_specs(args: argparse.Namespace) -> int:
    registry = default_registry()
    specs = [spec.to_dict() for spec in registry.all()]
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(specs, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print(f"[OK] NodeSpec dump saved: {args.output}")
    else:
        for spec in registry.all():
            print(f"{spec.spec_id}\t{spec.category}\t{spec.label}")
        print(f"[OK] specs={len(specs)}")
    return 0


CREATE_DEMO_KINDS = ('minimal', 'probe', 'color', 'logic-branch', 'logic-wait-until', 'logic-selector', 'variable', 'timer', 'expression', 'action-target-point', 'action-target-resource', 'action-target-move', 'complex-input-mouse', 'complex-input-keyboard', 'recognition-target-template', 'recognition-target-offset', 'recognition-target-fallback', 'template-match-binding', 'template-match-score-branch', 'color-match-binding', 'multi-color-binding', 'color-score-branch', 'coordinate-target-offset', 'capture-region-recognition-target', 'target-space-convert', 'run-report-template-success', 'run-report-color-success', 'run-report-recognition-miss', 'debug-artifact-template', 'debug-artifact-color', 'debug-artifact-coordinate-target', 'debug-preview-template', 'debug-preview-color', 'debug-preview-coordinate-target', 'watcher-template-hit', 'watcher-color-hit', 'monitor-wait-event', 'watcher-target-click', 'watcher-report-preview', 'global-watcher-contract', 'watcher-vision-headless-audit', 'watcher-template-headless-action-target', 'detection-bus-watcher-template-publish', 'detection-bus-watcher-multi-template-publish', 'detection-bus-watcher-color-publish', 'detection-bus-watcher-multi-color-publish', 'detection-bus-monitor-wait-event-result-projection', 'detection-bus-monitor-wait-event-guarded-ack', 'detection-bus-monitor-wait-event-shadow-route-decision', 'detection-bus-monitor-wait-event-shadow-route-safety', 'detection-bus-monitor-wait-event-promotion-readiness', 'detection-bus-monitor-wait-event-controlled-route-feature-flag', 'detection-bus-monitor-wait-event-controlled-route-fault-injection', 'detection-bus-monitor-multi-template-query-claim', 'detection-bus-monitor-multi-template-ack-legacy-accept', 'detection-bus-monitor-multi-template-result-projection', 'detection-bus-monitor-multi-template-shadow-route-decision', 'detection-bus-monitor-multi-template-shadow-route-safety', 'detection-bus-monitor-multi-template-promotion-readiness', 'detection-bus-monitor-multi-template-controlled-route-feature-flag', 'detection-bus-monitor-multi-template-controlled-route-fault-injection', 'detection-bus-monitor-query-claim', 'detection-bus-monitor-ack-legacy-accept', 'detection-bus-monitor-result-projection', 'detection-bus-monitor-shadow-route-decision', 'detection-bus-monitor-shadow-route-safety', 'detection-bus-monitor-promotion-readiness', 'detection-bus-monitor-controlled-route-feature-flag', 'detection-bus-monitor-controlled-route-fault-injection', 'bound-window-watcher-template-headless-action-target', 'controlled-bound-window-real-click', 'bound-window-watcher-template-headless-action-target-safety', 'watcher-template-headless-action-target-miss', 'watcher-color-headless-action-target', 'watcher-color-headless-action-target-miss', 'watcher-multi-color-headless-action-target', 'watcher-multi-color-headless-action-target-miss', 'watcher-multi-template-headless-action-target', 'watcher-multi-template-headless-action-target-miss', 'watcher-stable-hits', 'watcher-timeout', 'watcher-cooldown', 'watcher-rearm', 'watcher-target-click-advanced', 'watcher-target-offset', 'watcher-target-random', 'watcher-target-fallback', 'multi-template-match-best-score', 'multi-template-match-priority', 'multi-template-target-click', 'multi-template-miss-fallback', 'watcher-multi-template', 'watcher-multi-template-resource-input', 'output-backend-dry-run', 'output-backend-bound-window-contract', 'strict-port-action-target', 'auto-data-link-recognition-target', 'auto-data-link-action-target-click', 'flow-sequence-data-fanout', 'condition-group-expression', 'condition-group-recognition-score', 'condition-group-template-cases', 'condition-group-target-click', 'condition-group-none-matched', 'condition-predicate-recognition-group', 'condition-predicate-target-exists', 'condition-predicate-bool-logic', 'condition-group-active-eval', 'wait-any-active-eval', 'wait-any-timeout', 'state-machine-scope', 'state-machine-scope-event-bus', 'state-machine-scope-watcher-monitor', 'state-machine-assert-failure', 'headless-template-action-target-dry-run', 'headless-template-action-target-miss', 'headless-wait-template-action-target', 'headless-wait-template-action-target-timeout', 'headless-multi-template-action-target', 'headless-multi-template-action-target-miss', 'headless-wait-multi-template-action-target', 'headless-wait-multi-template-action-target-timeout', 'headless-color-action-target', 'headless-color-action-target-miss', 'headless-multi-color-action-target', 'headless-multi-color-action-target-miss', 'headless-wait-color-action-target', 'headless-wait-color-action-target-timeout', 'headless-wait-multi-color-action-target', 'headless-wait-multi-color-action-target-timeout', 'headless-condition-group-action-target', 'headless-condition-group-none', 'headless-wait-any-action-target', 'headless-wait-any-timeout', 'headless-condition-group-priority', 'headless-wait-any-priority')

def cmd_project_bundle(args: argparse.Namespace) -> int:
    return int(print_project_bundle_result(
        export_project=args.export_project or "",
        output=args.output,
        check_bundle=args.check_bundle or "",
        import_bundle=args.import_bundle or "",
        self_test=bool(args.self_test),
        strict_missing=bool(args.strict_missing),
    ))


def cmd_qt_shell(args: argparse.Namespace) -> int:
    from automation_studio.ui_qt.app import run_qt_shell

    return int(run_qt_shell(project_path=args.project or None))


COMMANDS = (
    RegisteredCommand(
        spec=CommandSpec(
            name="create-demo",
            handler_name="cmd_create_demo",
            category=CommandCategory.AUTHORING,
            authority_class="NO_RUNTIME_AUTHORITY",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.authoring_commands",
            help="create a blueprint_v2 demo project",
        ),
        arguments=(
            ArgumentSpec(("--kind",), {"choices": CREATE_DEMO_KINDS, "default": "minimal"}),
            ArgumentSpec(("--output",), {"default": "examples/minimal_demo.blueprint_v2.json"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="validate",
            handler_name="cmd_validate",
            category=CommandCategory.AUTHORING,
            authority_class="NO_RUNTIME_AUTHORITY",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.authoring_commands",
            help="validate a blueprint_v2 project",
        ),
        arguments=(ArgumentSpec(("project",), {}),),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="compile",
            handler_name="cmd_compile",
            category=CommandCategory.AUTHORING,
            authority_class="NO_RUNTIME_AUTHORITY",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.authoring_commands",
            help="compile blueprint_v2 to runtime_plan",
        ),
        arguments=(
            ArgumentSpec(("project",), {}),
            ArgumentSpec(("--output",), {"default": "runs/latest/runtime_plan.json"}),
            ArgumentSpec(("--subblueprint-plan-only",), {"action": "store_true", "help": "emit non-executable SubBlueprint call-plan records instead of rejecting call nodes"}),
            ArgumentSpec(("--max-depth",), {"type": int, "default": 32, "help": "maximum SubBlueprint dependency depth for plan-only compilation"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="specs",
            handler_name="cmd_specs",
            category=CommandCategory.AUTHORING,
            authority_class="NO_RUNTIME_AUTHORITY",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.authoring_commands",
            help="list or dump builtin NodeSpecs",
        ),
        arguments=(ArgumentSpec(("--output",), {"default": ""}),),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="project-bundle",
            handler_name="cmd_project_bundle",
            category=CommandCategory.AUTHORING,
            authority_class="NO_RUNTIME_AUTHORITY",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.authoring_commands",
            help="export/check/import a project bundle with manifest and resource audit",
        ),
        arguments=(
            ArgumentSpec(("--export",), {"dest": "export_project", "default": "", "help": "blueprint_v2 project to export into a bundle directory or zip"}),
            ArgumentSpec(("--check",), {"dest": "check_bundle", "default": "", "help": "bundle directory or zip to validate"}),
            ArgumentSpec(("--import",), {"dest": "import_bundle", "default": "", "help": "bundle directory or zip to copy into --output"}),
            ArgumentSpec(("--output",), {"default": "runs/latest/project_bundle", "help": "bundle output/import directory or export zip path"}),
            ArgumentSpec(("--strict-missing",), {"action": "store_true", "help": "treat missing external path references as errors"}),
            ArgumentSpec(("--self-test",), {"action": "store_true", "help": "export/check/import the V4.17.3 scope watcher demo as a deterministic bundle smoke test"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="qt-shell",
            handler_name="cmd_qt_shell",
            category=CommandCategory.AUTHORING,
            authority_class="NO_RUNTIME_AUTHORITY",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.authoring_commands",
            help="start experimental PySide6 Qt Shell",
        ),
        arguments=(
            ArgumentSpec(("--project",), {"default": "", "help": "optional blueprint_v2 project path"}),
        ),
    ),
)



__all__ = [
    "COMMANDS",
    "CREATE_DEMO_KINDS",
    "make_demo_project",
    "cmd_create_demo",
    "cmd_validate",
    "cmd_compile",
    "cmd_specs",
]
