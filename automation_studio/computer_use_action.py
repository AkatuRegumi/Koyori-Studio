"""Product-owned admission and Saved Blueprint materialization for one desktop step."""
from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path, PureWindowsPath
import sys
from typing import Any

from automation_studio.authoritative_visual_coordinates import screen_point_in_region
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource
from automation_studio.blueprint_v2.models import BlueprintInterfaceBinding, BlueprintInterfaceDefinition, BlueprintInterfacePort, Position
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.external_integration import EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE
from automation_studio.input_backend_registry import (
    FOREGROUND_POINTER_MODES, RELATIVE_MOUSE_MOVE, relative_mouse_params, valid_hotkey_hold,
)
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.services.input_service import InputRequest, normalize_keyboard_key, validate_keyboard_request
from automation_studio.services.window_service import WindowInfo
from provider_workers.computer_use_protocol import ACTION_DEFAULTS, ACTION_FIELDS, PROPOSAL_SCHEMA


class ComputerUseRejection(ValueError):
    """A failed desktop proposal stays a structured observation for the next turn."""


@dataclass(frozen=True)
class WindowRule:
    process: str
    title_contains: str = ""
    sensitive: bool = False
    hwnd: int | None = None

    def matches(self, window: WindowInfo) -> bool:
        return ((self.hwnd is None or self.hwnd == window.hwnd)
                and PureWindowsPath(window.process_executable).name.casefold() == self.process.casefold()
                and self.title_contains.casefold() in window.title.casefold())


@dataclass(frozen=True)
class ComputerUsePolicy:
    windows: tuple[WindowRule, ...]
    monitor_index: int = 0
    allowed_actions: tuple[str, ...] = tuple(ACTION_FIELDS)
    sensitive_actions: tuple[str, ...] = ()
    confirmed_real_input: bool = False
    any_visible_window: bool = False
    approved_application_ids: tuple[str, ...] = ()
    coordinate_grid_overlay: bool = False
    deepseek_thinking: bool = False
    approved_external_capabilities: tuple[tuple[str, str], ...] = ()
    pointer_mode: str = "set_cursor_pos"

    def __post_init__(self):
        if type(self.monitor_index) is not int or self.monitor_index < 0:
            raise ValueError("COMPUTER_USE_MONITOR_INVALID")
        if not self.allowed_actions or set(self.allowed_actions) - ACTION_FIELDS.keys():
            raise ValueError("COMPUTER_USE_POLICY_ACTION_INVALID")
        if set(self.sensitive_actions) - set(self.allowed_actions):
            raise ValueError("COMPUTER_USE_POLICY_SENSITIVE_ACTION_INVALID")
        if self.pointer_mode not in FOREGROUND_POINTER_MODES:
            raise ValueError("FOREGROUND_POINTER_MODE_INVALID")
        if ((not self.windows and not self.any_visible_window and not self.approved_application_ids
             and not self.approved_external_capabilities)
                or any(not window.process.strip() for window in self.windows)):
            raise ValueError("COMPUTER_USE_WINDOW_ALLOWLIST_REQUIRED")

    @property
    def scope(self):
        return "DISPLAY" if self.monitor_index else "DESKTOP"


@dataclass(frozen=True)
class DesktopObservation:
    frame_id: str
    region: tuple[int, int, int, int]
    geometry: dict
    captured_at: float
    windows: tuple[WindowInfo, ...]
    foreground_hwnd: int
    evidence_path: Path | None = None


@dataclass(frozen=True)
class DesktopAction:
    kind: str
    window: WindowInfo | None
    params: dict
    points: tuple[tuple[int, int], ...] = ()
    confirmation_required: bool = False
    external_read_only: bool = False


POINTER = {
    "click": ("input.click_target", "mouse_click"),
    "right_click": ("input.click_target", "mouse_click"),
    "double_click": ("input.double_click_target", "mouse_double_click"),
    "drag": ("input.drag_target", "mouse_drag"),
    "scroll": ("input.scroll_target", "mouse_scroll"),
}
SENSITIVE_PROCESSES = frozenset({
    "cmd.exe", "powershell.exe", "pwsh.exe", "wt.exe", "windowsterminal.exe",
    "conhost.exe", "regedit.exe", "taskmgr.exe", "mmc.exe", "systemsettings.exe",
})
KEYBOARD = {
    "key_press": ("input.key_press", "key_press"),
    "hotkey": ("input.hotkey", "hotkey"),
    "key_sequence": ("input.key_sequence", "key_sequence"),
    "type_text": ("input.type_text", "type_text"),
}
DESKTOP_INPUT = POINTER | KEYBOARD | {RELATIVE_MOUSE_MOVE: ("input.mouse_move_relative", RELATIVE_MOUSE_MOVE)}


def _point_in_scope(point, observation):
    return (screen_point_in_region(point, observation.region)
            and any(screen_point_in_region(point, display["region"]) for display in observation.geometry["displays"]))


def window_policy(window, observation, policy):
    """One eligibility projection and admission predicate for enumerated windows."""
    if window.process_id == os.getpid() or not window.process_id or not window.process_executable:
        return "COMPUTER_USE_WINDOW_NOT_ALLOWED", False
    rules = [rule for rule in policy.windows if rule.matches(window)]
    if not rules and not policy.any_visible_window:
        return "COMPUTER_USE_WINDOW_NOT_ALLOWED", False
    if window.client_rect is None:
        return "COMPUTER_USE_WINDOW_NOT_OBSERVED", False
    rect = window.rect if policy.scope == "DISPLAY" else window.client_rect
    left, top, width, height = rect.to_xywh()
    if width <= 0 or height <= 0 or not all(_point_in_scope(point, observation)
                                            for point in ((left, top), (left + width - 1, top + height - 1))):
        return "COMPUTER_USE_WINDOW_OUT_OF_SCOPE", False
    process = PureWindowsPath(window.process_executable).name.casefold()
    return "", process in SENSITIVE_PROCESSES or any(rule.sensitive for rule in rules)


def desktop_point_to_screen(raw, region):
    if not isinstance(raw, dict) or raw.keys() != {"space", "x", "y"}:
        raise ComputerUseRejection("COMPUTER_USE_POINT_INVALID")
    x, y = raw["x"], raw["y"]
    if any(type(item) not in (int, float) or not isfinite(item) for item in (x, y)):
        raise ComputerUseRejection("COMPUTER_USE_POINT_INVALID")
    if raw["space"] == "normalized" and 0 <= x < 1 and 0 <= y < 1:
        left, top, width, height = region
        return left + int(x * width), top + int(y * height)
    if raw["space"] == "screen" and int(x) == x and int(y) == y:
        return int(x), int(y)
    raise ComputerUseRejection("COMPUTER_USE_POINT_INVALID")


def _point(raw, observation):
    point = desktop_point_to_screen(raw, observation.region)
    if not _point_in_scope(point, observation):
        raise ComputerUseRejection("COMPUTER_USE_POINT_OUT_OF_SCOPE")
    return point


def _bounded_int(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ComputerUseRejection("COMPUTER_USE_ACTION_BOUNDS_INVALID")
    return value


def _literal(value, limit):
    if not isinstance(value, str) or not value or len(value) > limit or not value.isprintable():
        raise ComputerUseRejection("COMPUTER_USE_TEXT_INVALID")
    return value


def _key(value):
    key = normalize_keyboard_key(_literal(value, 32))
    if not validate_keyboard_request(InputRequest(action="key_press", key=key))[0]:
        raise ComputerUseRejection("COMPUTER_USE_KEYS_INVALID")
    return key


def _keys(value, action):
    limit = 4 if action == "hotkey" else 12
    minimum = 2 if action == "hotkey" else 1
    if not isinstance(value, list) or not minimum <= len(value) <= limit:
        raise ComputerUseRejection("COMPUTER_USE_KEYS_INVALID")
    keys = [_key(key) for key in value]
    separator = "+" if action == "hotkey" else ","
    if any(separator in key for key in keys):
        raise ComputerUseRejection("COMPUTER_USE_KEYS_INVALID")
    return keys, separator


def _high_impact_keys(keys):
    names = {key.removesuffix("left").removesuffix("right") for key in keys}
    return bool(
        names.intersection({"win", "win32", "windows", "command", "cmd", "super", "apps"})
        or {"alt", "f4"} <= names or {"ctrl", "alt", "delete"} <= names
        or {"shift", "delete"} <= names or {"alt", "tab"} <= names
    )


def admit_desktop_action(raw, observation: DesktopObservation, policy: ComputerUsePolicy, *,
                         external_integration_host=None) -> DesktopAction:
    action = raw.get("action")
    if not isinstance(action, str) or action not in policy.allowed_actions:
        raise ComputerUseRejection("COMPUTER_USE_ACTION_NOT_ALLOWED")
    expected = {"schema", "action", "frame_id", "window_ref"} | ACTION_FIELDS[action].keys()
    defaults = ACTION_DEFAULTS.get(action, {})
    if not (expected - defaults.keys() <= raw.keys() <= expected) or raw["schema"] != PROPOSAL_SCHEMA or not isinstance(raw["window_ref"], str):
        raise ComputerUseRejection("COMPUTER_USE_PROPOSAL_SHAPE_INVALID")
    raw = {**defaults, **raw}
    if raw["frame_id"] != observation.frame_id:
        raise ComputerUseRejection("COMPUTER_USE_FRAME_NOT_CURRENT")
    if action == "wait":
        if raw["window_ref"]:
            raise ComputerUseRejection("COMPUTER_USE_WAIT_HAS_TARGET")
        return DesktopAction(action, None, {"seconds": _bounded_int(raw["duration_ms"], 1, 3000) / 1000},
                             confirmation_required=action in policy.sensitive_actions)

    if not policy.confirmed_real_input and action != "ocr_read":
        raise ComputerUseRejection("COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED")
    if action == "mcp_call":
        pair = raw["provider_id"], raw["capability_id"]
        if (raw["window_ref"] or pair not in policy.approved_external_capabilities
                or external_integration_host is None):
            raise ComputerUseRejection("COMPUTER_USE_EXTERNAL_CAPABILITY_NOT_ALLOWED")
        approved = external_integration_host.capability_policy_snapshot(*pair)
        if not approved or not approved["allow_invoke"]:
            raise ComputerUseRejection("COMPUTER_USE_EXTERNAL_CAPABILITY_NOT_ALLOWED")
        arguments = raw["arguments"]
        if not isinstance(arguments, dict):
            raise ComputerUseRejection("COMPUTER_USE_EXTERNAL_ARGUMENTS_NOT_OBJECT")
        try:
            json.dumps(arguments, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise ComputerUseRejection("COMPUTER_USE_EXTERNAL_ARGUMENTS_INVALID_JSON") from exc
        read_only = approved["side_effect_class"] == "OBSERVE"
        return DesktopAction(action, None, {key: raw[key] for key in ACTION_FIELDS[action]},
                             confirmation_required=not read_only or action in policy.sensitive_actions,
                             external_read_only=read_only)
    if action == "launch_application":
        app_id = raw["application_id"]
        if not isinstance(app_id, str) or app_id not in policy.approved_application_ids:
            raise ComputerUseRejection("APPROVED_APPLICATION_ID_NOT_ALLOWLISTED")
        if raw["window_ref"] or policy.scope != "DESKTOP":
            raise ComputerUseRejection("COMPUTER_USE_APPLICATION_LAUNCH_REQUIRES_DESKTOP")
        return DesktopAction(action, None, {"application_id": app_id}, confirmation_required=True)
    if action == "focus_window" and not raw["window_ref"]:
        raise ComputerUseRejection("COMPUTER_USE_WINDOW_REF_REQUIRED")
    ref = raw["window_ref"] or f"window:{observation.foreground_hwnd:x}"
    window = next((item for item in observation.windows if f"window:{item.hwnd:x}" == ref), None)
    if window is None:
        raise ComputerUseRejection("COMPUTER_USE_WINDOW_NOT_OBSERVED")
    rejection, sensitive = window_policy(window, observation, policy)
    if rejection:
        raise ComputerUseRejection(rejection)
    if action == "focus_window" and window.hwnd == observation.foreground_hwnd:
        raise ComputerUseRejection("COMPUTER_USE_WINDOW_ALREADY_FOREGROUND")
    if action != "focus_window" and window.hwnd != observation.foreground_hwnd:
        raise ComputerUseRejection("COMPUTER_USE_WINDOW_NOT_FOREGROUND")
    left, top, width, height = window.client_rect.to_xywh()
    sensitive = sensitive or action in policy.sensitive_actions
    points = ()
    params: dict[str, Any] = {}
    if action in POINTER:
        names = ("start", "end") if action == "drag" else ("point",)
        points = tuple(_point(raw[name], observation) for name in names)
        if any(not screen_point_in_region(point, (left, top, width, height)) for point in points):
            raise ComputerUseRejection("COMPUTER_USE_POINT_OUTSIDE_CLIENT")
        if action == "drag":
            params["duration_ms"] = _bounded_int(raw["duration_ms"], 20, 1000)
        if action == "scroll":
            params["clicks"] = _bounded_int(raw["clicks"], -5, 5)
            if not params["clicks"]:
                raise ComputerUseRejection("COMPUTER_USE_SCROLL_ZERO")
        if action == "right_click":
            params["button"] = "right"
    elif action == RELATIVE_MOUSE_MOVE:
        try:
            params = relative_mouse_params(raw)
        except ValueError as exc:
            raise ComputerUseRejection(str(exc)) from exc
    elif action == "key_press":
        key = _key(raw["key"])
        sensitive = sensitive or _high_impact_keys((key,))
        params.update(key=key, duration=_bounded_int(raw["hold_ms"], 20, 2000) / 1000)
    elif action in {"hotkey", "key_sequence"}:
        keys, separator = _keys(raw["keys"], action)
        sensitive = sensitive or _high_impact_keys(keys)
        params["keys" if action == "hotkey" else "sequence"] = separator.join(keys)
        if action == "key_sequence":
            params["interval_ms"] = 65
        else:
            hold_ms = raw["hold_ms"]
            if not valid_hotkey_hold(hold_ms):
                raise ComputerUseRejection("HOTKEY_HOLD_MS_INVALID")
            if hold_ms:
                params["hold_ms"] = hold_ms
    elif action == "type_text":
        params["text"] = _literal(raw["text"], 256)
    elif action == "ocr_read":
        expected_text = raw["expected_text"]
        if expected_text is not None:
            params["expected_text"] = _literal(expected_text, 256)
        region = raw["region"]
        if region is not None:
            if (not isinstance(region, dict) or region.keys() != {"x", "y", "width", "height"}
                    or any(type(value) is not int for value in region.values())):
                raise ComputerUseRejection("COMPUTER_USE_OCR_REGION_INVALID")
            x, y, w, h = (region[key] for key in ("x", "y", "width", "height"))
            if w <= 0 or h <= 0 or x < left or y < top or x + w > left + width or y + h > top + height:
                raise ComputerUseRejection("COMPUTER_USE_OCR_REGION_OUTSIDE_CLIENT")
            params["region"] = {"x": x - left, "y": y - top, "width": w, "height": h}
    return DesktopAction(action, window, params, points, sensitive)


def materialize_desktop_action(action: DesktopAction, policy: ComputerUsePolicy, *, restore_focus=False,
                               replay_selector=None, include_scene_source=True, replay_template=None,
                               effect_verification=None, template_threshold=0.95) -> BlueprintV2Project:
    project = BlueprintV2Project(name=f"Computer Use · {action.kind}", entry_node="start",
                                 settings={"run_timeout_ms": 15000})

    def node(name, spec, **params):
        project.nodes.append(BlueprintV2Node(name, spec, params=params))

    def link(source, sport, dest, dport, kind="data"):
        project.edges.append(BlueprintV2Edge(f"{source}_{sport}_{dest}_{dport}", kind, source, sport, dest, dport))

    def resource(name, kind, value):
        project.resources.append(BlueprintV2Resource(name, kind, name, value))
        node(name, f"resource.{kind}", resource_id=name)

    def add_policy(actions, duration, *, spaces):
        value = {"schema": "supervised_desktop_io_policy_resource_v0_1", "policy_id": "computer.use.step",
                 "mode": "supervised_broad_desktop_real",
                 "capture_scope": "monitor" if policy.monitor_index else "virtual_desktop",
                 "allowed_actions": list(actions), "allowed_coordinate_spaces": spaces,
                 "max_actions": len(actions), "max_total_duration_ms": duration, "max_actions_per_second": 1,
                 "max_action_burst": len(actions), "max_target_age_ms": 5000,
                 "require_fresh_action_target": True, "allow_human_takeover": True}
        if policy.monitor_index:
            value["monitor_index"] = policy.monitor_index
        resource("policy", "supervised_desktop_io_policy", value)

    def bind_output(consumer, output):
        link(output, "output_transport", consumer, "output_transport", "resource")
        link("policy", "supervised_desktop_io_policy", consumer, "supervised_desktop_io_policy", "resource")

    node("start", "core.start")
    node("done", "core.log", message=f"Computer Use completed {action.kind}")
    if action.kind == "wait":
        node("wait", "core.wait", **action.params)
        link("start", "success", "wait", "exec_in", "exec")
        link("wait", "success", "done", "exec_in", "exec")
        return project
    if action.kind == "mcp_call":
        from automation_studio.external_native_input_backend import (
            EXTERNAL_NATIVE_CAPABILITY_BACKEND, EXTERNAL_NATIVE_INVOKE_ACTION,
        )

        timeout_ms = 30000
        duration = timeout_ms + 1000
        project.settings.update(run_timeout_ms=duration)
        provider_id, capability_id = action.params["provider_id"], action.params["capability_id"]
        suffix = sha256(json.dumps([provider_id, capability_id, action.external_read_only]).encode()).hexdigest()[:16]
        output = f"output_ext_{suffix}"
        settings = {"provider_id": provider_id, "capability_id": capability_id, "timeout_ms": timeout_ms}
        if action.external_read_only:
            settings["invocation_purpose"] = EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE
        resource(output, "output_transport", {
            "schema": "output_transport_resource_v0_1", "transport_id": output,
            "backend_id": EXTERNAL_NATIVE_CAPABILITY_BACKEND, "enabled": True, "fallback_policy": "none",
            "settings": settings,
        })
        add_policy([EXTERNAL_NATIVE_INVOKE_ACTION], duration, spaces=["screen"])
        node("action", "input.external_capability_invoke", arguments=action.params["arguments"])
        bind_output("action", output)
        link("start", "success", "action", "exec_in", "exec")
        link("action", "success", "done", "exec_in", "exec")
        return project

    project.settings.update(execution_scope=policy.scope, real_perception=True)
    monitor = policy.monitor_index
    source = {"schema": "capture_source_resource_v0_1", "source_id": "computer.use.desktop",
              "source_kind": "display" if monitor else "virtual_desktop", "coordinate_space": "screen",
              "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1}}
    if monitor:
        source["monitor_index"] = monitor
    resource("capture", "capture_source", source)
    resource("capture_transport", "capture_transport", {
        "schema": "capture_transport_resource_v0_1", "transport_id": "computer.use.mss",
        "provider_id": "mss_virtual_desktop", "enabled": True, "allow_real_capture": True, "fallback_policy": "none",
    })
    effect = "FOCUS_WINDOW" if restore_focus or action.kind == "focus_window" else "OBSERVE"
    strategy = "window_rebind"
    target = {"schema": "target_descriptor_v0_1", "kind": "window"}
    if action.kind == "launch_application":
        effect, strategy = "LAUNCH_APPLICATION", "approved_application_launch"
        target.update(action.params)
    elif replay_selector is not None:
        target.update(replay_selector)
    else:
        target.update(process_name=PureWindowsPath(action.window.process_executable).name,
                      expected_identity=f"window:{action.window.hwnd:x}")
    node("operator", "resource.desktop_operator_profile", schema="desktop_operator_profile_v0_1",
         profile_id="computer.use.target", strategy_allowlist=[strategy], side_effect_allowlist=[effect],
         max_attempts=1, binding_ttl_ms=5000, require_exact_identity=True,
         manual_approval_required_for_launch=True)
    node("goal", "data.literal", value={
        "schema": "environment_goal_request_v0_1", "goal_id": "computer.use.window",
        "target": target, "preferred_strategies": [strategy], "side_effect_policy": effect,
    })
    node("resolve", "desktop.resolve_target")
    node("admit", "desktop.admit_target_binding")
    node("consume", "desktop.consume_target_binding")
    link("goal", "value", "resolve", "goal_request")
    link("operator", "desktop_operator_profile", "resolve", "operator_profile", "resource")
    for dest in ("admit", "consume"):
        for port in ("resolved_binding", "ready_receipt", "health_snapshot"):
            link("resolve", port, dest, port)
    chain = ["start", "goal", "resolve", "admit", "consume"]
    if include_scene_source:
        observers = [{
            "observer_id": "frame_sample", "observer_type": "rgb_region_coverage",
            "params": {"sample_region": {"x": 0, "y": 0, "width": 1, "height": 1}, "target_rgb": [0, 0, 0]},
            "output": {"kind": "scalar_measurement", "scene_path": "measurements.desktop_sample"},
        }]
        if effect_verification is not None:
            observer, verifier = _desktop_effect_observer(effect_verification)
            observers.append(observer)
            if observer["observer_type"] == "rgb_patch_template":
                resource("effect_template", "template_image", {"path": effect_verification["template_path"]})
        node("observe", "orchestrator.scene_state_source",
             perception_profile={"coordinate_space": "screen", "observers": observers})
        for binding in ("capture", "capture_transport"):
            port = "capture_source" if binding == "capture" else binding
            link(binding, port, "observe", port, "resource")
        if effect_verification is None or replay_template is None:
            chain.append("observe")
    if (action.kind in POINTER and replay_template is None) or action.kind == "ocr_read" or not include_scene_source:
        expected_text = action.params.get("expected_text", "")
        node("ocr", "vision.ocr_read", backend_id="rapidocr", active_target_client=True, languages="eng+chi_sim",
             match_mode=action.params.get("match_mode", "contains" if expected_text else "always"),
             expected_text=expected_text)
        region = action.params.get("region")
        if region is not None:
            node("region", "resource.region", **region, space="window_client")
            link("region", "region", "ocr", "region", "resource")
        chain.append("ocr")
    if replay_template is not None:
        template_id, path, offset_x, offset_y = replay_template
        resource(template_id, "template_image", {"path": path, "threshold": template_threshold})
        node("wait_template", "vision.wait_template_match", active_target_client=True,
             threshold=template_threshold, timeout=5.0, interval=0.2)
        link(template_id, "template", "wait_template", "template", "resource")
        link("capture", "capture_source", "wait_template", "capture_source", "resource")
        chain.append("wait_template")
        if effect_verification is None:
            node("recognized_target", "target.from_recognition", require_match=True,
                 offset_x=offset_x, offset_y=offset_y, max_issue_source_frame_age_ms=5000)
            link("wait_template", "result", "recognized_target", "recognition")
        else:
            # Bind the action target and causal baseline to the same fresh frame.
            observers.append({
                "observer_id": "replay_button", "observer_type": "rgb_patch_template",
                "params": {"template_resource_id": template_id, "minimum_similarity": template_threshold,
                           "search_region_space": "active_target_client"},
                "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "replay_button"},
            })
            node("recognized_target", "target.from_scene_state", offset_x=offset_x, offset_y=offset_y)
            link("observe", "scene_state", "recognized_target", "scene_state")
            chain.append("observe")
        link("recognized_target", "target", "action", "target")
        chain.append("recognized_target")
    elif action.kind in POINTER:
        ports = ("from_target", "to_target") if action.kind == "drag" else ("target",)
        for index, ((x, y), port) in enumerate(zip(action.points, ports)):
            coordinate_space = "screen"
            if replay_selector is not None:
                client = action.window.client_rect
                x, y = x - client.left, y - client.top
                coordinate_space = "capture"
            literal, target = f"point_{index}", f"target_{index}"
            node(literal, "data.literal", value={"x": x, "y": y})
            node(target, "target.from_structured_geometry", geometry_path="$", geometry_kind="point",
                 coordinate_space=coordinate_space, require_evidence=True)
            link(literal, "value", target, "record")
            link("ocr", "result", target, "evidence")
            link(target, "target", "action", port)
            chain.extend((literal, target))
    consumers = {"consume": "focus_window"} if effect in {"FOCUS_WINDOW", "LAUNCH_APPLICATION"} else {}
    if action.kind in DESKTOP_INPUT:
        spec, consumers["action"] = DESKTOP_INPUT[action.kind]
        node("action", spec, **action.params)
        chain.append("action")
    if consumers:
        resource("output", "output_transport", {
            "schema": "output_transport_resource_v0_1", "transport_id": "computer.use.output",
            "backend_id": "foreground_pyautogui", "enabled": True, "fallback_policy": "none",
            "settings": {
                "pointer_mode": policy.pointer_mode,
                **({"keyboard_mode": "win32_scancode"} if sys.platform == "win32" else {}),
            },
        })
        add_policy(consumers.values(), 15000, spaces=["screen", "capture"] if replay_selector is not None else ["screen"])
        for consumer in consumers:
            bind_output(consumer, "output")
    if effect_verification is not None:
        project.settings["run_timeout_ms"] += verifier["timeout_ms"]
        node("verify_effect", "perception.verify_action_effect", **verifier)
        link("observe", "scene_state", "verify_effect", "scene_state")
        link("action", "action_receipt", "verify_effect", "action_receipt")
        chain.append("verify_effect")
    chain.append("done")
    for source_id, dest in zip(chain, chain[1:]):
        link(source_id, "success", dest, "exec_in", "exec")
    return project


def _desktop_effect_observer(effect):
    kind = effect.get("kind")
    region = effect.get("region")
    timeout_ms = effect.get("timeout_ms", 5000)
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 15000:
        raise ComputerUseRejection("COMPUTER_USE_EFFECT_TIMEOUT_INVALID")
    fields = ("x", "y", "width", "height")
    if region is not None and (not isinstance(region, dict) or set(region) != set(fields)
            or any(type(region[key]) is not int for key in fields)
            or min(region["x"], region["y"]) < 0 or min(region["width"], region["height"]) <= 0):
        raise ComputerUseRejection("COMPUTER_USE_EFFECT_REGION_INVALID")
    if kind in {"template_present", "template_absent"} and effect.get("template_path"):
        path, output_kind, observer_type = "ui.replay_effect", "presence_flag", "rgb_patch_template"
        params = {"template_resource_id": "effect_template", "minimum_similarity": 0.95}
        if region is not None:
            params.update(search_region=region, search_region_space="capture")
        expected = kind == "template_present"
        value_path = path
    elif kind == "ocr_text":
        expected = effect.get("expected_text")
        if region is None or not isinstance(expected, str) or not expected.strip() or len(expected) > 256:
            raise ComputerUseRejection("COMPUTER_USE_EFFECT_OCR_ASSERTION_INVALID")
        path, output_kind, observer_type = "text.replay_effect", "text_observation", "ocr_text"
        params = {"region": region, "backend_id": "rapidocr", "languages": "eng+chi_sim", "match_mode": "always"}
        value_path = path + ".value"
    else:
        raise ComputerUseRejection("COMPUTER_USE_EFFECT_KIND_OR_TEMPLATE_INVALID")
    return (
        {"observer_id": "replay_effect", "observer_type": observer_type, "params": params,
         "output": {"kind": output_kind, "scene_path": path}},
        {"effect_kind": "scene_path_equals", "scene_path": value_path, "expected_value": expected,
         "timeout_ms": timeout_ms},
    )


def bind_desktop_replay_interface(project, capability_id):
    entry_node = next(edge.dst_node for edge in project.edges if edge.src_node == project.entry_node)
    interface = project.blueprint_interface = BlueprintInterfaceDefinition(
        interface_id=capability_id, definition_document_id=capability_id, revision_or_hash="",
        ports=[
            BlueprintInterfacePort("invoke", "Invoke", "input", "exec", "exec", required=True),
            BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
        ],
        bindings=[
            BlueprintInterfaceBinding("invoke", entry_node, "exec_in"),
            BlueprintInterfaceBinding("completed", "done", "success"),
        ],
    )
    interface.revision_or_hash = canonical_interface_revision(interface)
    return derive_current_capability_export(project, capability_id=capability_id)


def compose_verified_desktop_blueprint(actions, policy: ComputerUsePolicy, *, templates=None,
                                       capability_id="", review_goal="", effect_verification=None,
                                       template_threshold: float = 0.95,
                                       step_settle_ms: int = 0) -> BlueprintV2Project:
    """Compose canonical action fragments into one authored execution graph."""
    if type(template_threshold) not in (int, float) or not 0.70 <= template_threshold <= 0.99:
        raise ComputerUseRejection("COMPUTER_USE_REPLAY_TEMPLATE_THRESHOLD_INVALID")
    if type(step_settle_ms) is not int or not 0 <= step_settle_ms <= 5000:
        raise ComputerUseRejection("COMPUTER_USE_REPLAY_STEP_SETTLE_MS_INVALID")
    actions = tuple(action for action in actions if action.kind != "launch_application")
    if not actions:
        raise ComputerUseRejection("COMPUTER_USE_NO_REPLAYABLE_STEPS")
    if any(action.confirmation_required or (action.kind == "mcp_call" and not action.external_read_only) for action in actions):
        raise ComputerUseRejection("COMPUTER_USE_ONE_TIME_APPROVAL_CANNOT_BE_EXPORTED")
    # Export can supply crops lazily so option validation precedes image matching.
    templates = dict(templates or ())
    effect_index = None
    if effect_verification is not None:
        effect_index = next((index for index in range(len(actions), 0, -1)
                             if actions[index - 1].kind in DESKTOP_INPUT), None)
        if effect_index is None or not policy.confirmed_real_input:
            raise ComputerUseRejection("COMPUTER_USE_EFFECT_VERIFICATION_INPUT_REQUIRED")
        if actions[effect_index - 1].kind in POINTER and effect_index not in templates:
            raise ComputerUseRejection("COMPUTER_USE_EFFECT_VERIFICATION_RECOGNIZED_TARGET_REQUIRED")
    project = BlueprintV2Project(name="Computer Use · 已验证任务", entry_node="start",
                                 settings={"run_timeout_ms": 0})
    project.nodes.append(BlueprintV2Node("start", "core.start"))
    resources = {}
    action_budget = 0
    allowed_actions = set()
    coordinate_spaces = set()
    previous_node, previous_window = "start", None
    windows = {}
    for action in actions:
        if action.window is not None:
            windows.setdefault(action.window.hwnd, action.window)
    for index, action in enumerate(actions, 1):
        selector = None
        autofocus = False
        if action.window is not None:
            window = windows[action.window.hwnd]
            process = PureWindowsPath(window.process_executable).name
            selector = {"process_name": process}
            if window.title:
                selector["title_contains"] = window.title
            elif process.casefold() == "applicationframehost.exe" or sum(
                PureWindowsPath(item.process_executable).name.casefold() == process.casefold() for item in windows.values()
            ) > 1:
                raise ComputerUseRejection("COMPUTER_USE_REPLAY_WINDOW_TITLE_REQUIRED")
            autofocus = policy.confirmed_real_input and previous_window != window.hwnd
            previous_window = window.hwnd
            project.settings.update(execution_scope=policy.scope, real_perception=True)
        template = templates.get(index)
        replay_template = (f"replay_template_{index:03d}", *template) if template is not None else None
        fragment = materialize_desktop_action(
            action, policy, replay_selector=selector, restore_focus=autofocus, replay_template=replay_template,
            effect_verification=effect_verification if index == effect_index else None,
            template_threshold=template_threshold,
        )
        project.settings["run_timeout_ms"] += fragment.settings["run_timeout_ms"]
        shared = {item.id for item in fragment.resources}
        first = next(edge.dst_node for edge in fragment.edges if edge.src_node == "start")
        last = next(edge.src_node for edge in fragment.edges if edge.dst_node == "done")
        prefix = f"step_{index:03d}_"
        for item in fragment.resources:
            if item.id == "policy":
                action_budget += item.value["max_actions"]
                allowed_actions.update(item.value["allowed_actions"])
                coordinate_spaces.update(item.value["allowed_coordinate_spaces"])
            if item.id not in resources:
                resources[item.id] = item
                resource_node = next(node for node in fragment.nodes if node.id == item.id)
                project.nodes.append(replace(resource_node, position=Position(290 * len(resources), -270)))
        for offset, node in enumerate(node for node in fragment.nodes if node.id not in shared | {"start", "done"}):
            project.nodes.append(replace(node, id=prefix + node.id,
                                         position=Position(290 * (offset + 1), 230 * index)))
        for edge in fragment.edges:
            if edge.src_node != "start" and edge.dst_node != "done":
                src = edge.src_node if edge.src_node in shared else prefix + edge.src_node
                project.edges.append(replace(edge, id=prefix + edge.id, src_node=src, dst_node=prefix + edge.dst_node))
        if index > 1 and step_settle_ms:
            settle = prefix + "settle"
            project.nodes.append(BlueprintV2Node(settle, "core.wait", params={"seconds": step_settle_ms / 1000},
                                                position=Position(0, 230 * index)))
            project.edges.append(BlueprintV2Edge(prefix + "settle_in", "exec", previous_node, "success", settle, "exec_in"))
            project.settings["run_timeout_ms"] += step_settle_ms
            previous_node = settle
        project.edges.append(BlueprintV2Edge(prefix + "entry", "exec", previous_node, "success", prefix + first, "exec_in"))
        previous_node = prefix + last
    project.nodes.append(BlueprintV2Node("done", "core.log", params={"message": "Computer Use replay completed"},
                                        position=Position(290, 230 * (len(actions) + 1))))
    project.edges.append(BlueprintV2Edge("replay_done", "exec", previous_node, "success", "done", "exec_in"))
    if "policy" in resources:
        resources["policy"].value.update(max_actions=action_budget, max_total_duration_ms=project.settings["run_timeout_ms"],
                                         allowed_actions=sorted(allowed_actions), max_action_burst=min(action_budget, 128),
                                         allowed_coordinate_spaces=sorted(coordinate_spaces, key=("screen", "capture").index))
    project.resources = list(resources.values())
    if capability_id:
        export = bind_desktop_replay_interface(project, capability_id)
        project.project_capability_exports = [replace(
            export, display_name=project.name, description=review_goal,
            metadata={"computer_use_review_goal": review_goal},
        )]
    return project
