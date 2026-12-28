from __future__ import annotations

"""Single declarative authority for Koyori input/output backend descriptors.

This module owns backend identity and capability metadata only.  It does not
materialize implementations, dispatch input, select a backend, or provide a
fallback path.  Product surfaces project these descriptors; InputService binds
host implementations to the same identities.
"""

from dataclasses import asdict, dataclass
from typing import Any, Iterable


INPUT_BACKEND_DESCRIPTOR_SCHEMA = "input_backend_descriptor_v0_1"
OUTPUT_BACKEND_SPEC_SCHEMA = "output_backend_spec_v1"
INPUT_BACKEND_REGISTRY_CONTRACT = (
    "single_declarative_input_backend_descriptor_authority_"
    "no_selection_no_fallback_no_dispatch_v0_1"
)

FOREGROUND_POINTER_MODES = ("set_cursor_pos", "win32_sendinput", "win32_sendinput_relative")

RELATIVE_MOUSE_MOVE = "mouse_move_relative"
RELATIVE_MOUSE_PARAMS = {
    "dx": (-2000, 2000, 0),
    "dy": (-2000, 2000, 0),
    "steps": (1, 20, 1),
    "step_interval_ms": (0, 100, 8),
}


def valid_hotkey_hold(value: object) -> bool:
    return type(value) is int and (value == 0 or 20 <= value <= 2000)


def relative_mouse_params(values, *, allow_zero: bool = False) -> dict[str, int]:
    params = {}
    for field, (minimum, maximum, default) in RELATIVE_MOUSE_PARAMS.items():
        value = values.get(field, default)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f"RELATIVE_MOUSE_MOVE_PARAM_INVALID:{field}")
        params[field] = value
    if not allow_zero and params["dx"] == params["dy"] == 0:
        raise ValueError("RELATIVE_MOUSE_MOVE_ZERO_DELTA")
    return params


BROAD_MOUSE_ACTIONS = (
    "mouse_move",
    "mouse_click",
    "mouse_double_click",
    "mouse_down",
    "mouse_up",
    "mouse_press",
    "mouse_drag",
    "mouse_scroll",
)
BROAD_KEYBOARD_ACTIONS = (
    "key_press",
    "key_down",
    "key_up",
    "hotkey",
    "key_sequence",
    "type_text",
)
BROAD_DESKTOP_ACTIONS = (*BROAD_MOUSE_ACTIONS, *BROAD_KEYBOARD_ACTIONS)
KEYBOARD_PRIMITIVE_ACTIONS = ("key_press", "key_down", "key_up")
TARGETED_WIN32_ACTIONS = (
    *BROAD_MOUSE_ACTIONS,
    "key_press",
    "key_down",
    "key_up",
    "type_text",
)
EXTERNAL_NATIVE_INVOKE_ACTION = "external_capability_invoke"


@dataclass(frozen=True)
class InputBackendDescriptor:
    backend_id: str
    label: str
    description: str
    supported_actions: tuple[str, ...]
    managed_transport_settings: tuple[str, ...] = ()
    default_transport_settings: tuple[tuple[str, Any], ...] = ()
    dry_run: bool = False
    background: bool = False
    cursor_seized: bool = False
    requires_admin: bool = False
    supports_mouse: bool = False
    supports_keyboard: bool = False
    supports_drag: bool = False
    supports_scroll: bool = False
    supports_text: bool = False
    supports_hotkey: bool = False
    supports_window_handle: bool = False
    requires_foreground: bool = False
    foreground_policy: str = "none"
    requires_foreground_activation: bool = False
    actuation_authority_class: str = ""
    actuation_ownership_domain: str = ""
    actuation_target_scope: str = ""
    risk_level: str = "unknown"
    schema: str = INPUT_BACKEND_DESCRIPTOR_SCHEMA

    def validate(self) -> None:
        if not self.backend_id:
            raise ValueError("input backend descriptor requires backend_id")
        if not self.label:
            raise ValueError(f"input backend {self.backend_id!r} requires label")
        if not self.description:
            raise ValueError(f"input backend {self.backend_id!r} requires description")
        if not self.supported_actions:
            raise ValueError(f"input backend {self.backend_id!r} requires supported_actions")
        if len(set(self.supported_actions)) != len(self.supported_actions):
            raise ValueError(f"input backend {self.backend_id!r} has duplicate supported_actions")
        if len(set(self.managed_transport_settings)) != len(self.managed_transport_settings):
            raise ValueError(
                f"input backend {self.backend_id!r} has duplicate managed_transport_settings"
            )
        default_keys = tuple(str(key or "") for key, _value in self.default_transport_settings)
        if len(set(default_keys)) != len(default_keys):
            raise ValueError(
                f"input backend {self.backend_id!r} has duplicate default_transport_settings"
            )
        unmanaged_defaults = sorted(set(default_keys) - set(self.managed_transport_settings))
        if unmanaged_defaults:
            raise ValueError(
                f"input backend {self.backend_id!r} has defaults for unmanaged settings: "
                + ", ".join(unmanaged_defaults)
            )
        if self.requires_foreground_activation and not self.requires_foreground:
            raise ValueError(
                f"input backend {self.backend_id!r} cannot require foreground activation "
                "without requiring foreground"
            )
        if self.actuation_target_scope == "exact_window" and not self.supports_window_handle:
            raise ValueError(
                f"input backend {self.backend_id!r} exact_window scope requires window-handle support"
            )
        if self.dry_run and self.actuation_authority_class != "dry_run":
            raise ValueError(
                f"input backend {self.backend_id!r} dry_run descriptor must use dry_run authority"
            )

    @property
    def capabilities(self) -> tuple[str, ...]:
        values: list[str] = []
        for enabled, name in (
            (self.supports_mouse and any(action in BROAD_MOUSE_ACTIONS for action in self.supported_actions), "mouse"),
            (RELATIVE_MOUSE_MOVE in self.supported_actions, "relative_mouse"),
            (self.supports_keyboard, "keyboard"),
            (self.supports_drag, "drag"),
            (self.supports_scroll, "scroll"),
            (self.supports_text, "text"),
            (self.supports_hotkey, "hotkey"),
            (self.supports_window_handle, "window_handle"),
        ):
            if enabled:
                values.append(name)
        if EXTERNAL_NATIVE_INVOKE_ACTION in self.supported_actions:
            values.append("external_capability")
        return tuple(values)

    def to_spec(self) -> dict[str, Any]:
        return {
            "schema_version": OUTPUT_BACKEND_SPEC_SCHEMA,
            "descriptor_schema": self.schema,
            "registry_contract": INPUT_BACKEND_REGISTRY_CONTRACT,
            "backend_id": self.backend_id,
            "label": self.label,
            "description": self.description,
            "supported_actions": list(self.supported_actions),
            "capabilities": list(self.capabilities),
            "managed_transport_settings": list(self.managed_transport_settings),
            "default_transport_settings": {
                str(key): value for key, value in self.default_transport_settings
            },
            "dry_run": bool(self.dry_run),
            "background": bool(self.background),
            "cursor_seized": bool(self.cursor_seized),
            "requires_admin": bool(self.requires_admin),
            "supports_mouse": bool(self.supports_mouse),
            "supports_keyboard": bool(self.supports_keyboard),
            "supports_drag": bool(self.supports_drag),
            "supports_scroll": bool(self.supports_scroll),
            "supports_text": bool(self.supports_text),
            "supports_hotkey": bool(self.supports_hotkey),
            "supports_window_handle": bool(self.supports_window_handle),
            "requires_foreground": bool(self.requires_foreground),
            "foreground_policy": self.foreground_policy,
            "requires_foreground_activation": bool(self.requires_foreground_activation),
            "actuation_authority_class": self.actuation_authority_class,
            "actuation_ownership_domain": self.actuation_ownership_domain,
            "actuation_target_scope": self.actuation_target_scope,
            "risk_level": self.risk_level,
        }

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["supported_actions"] = list(self.supported_actions)
        payload["managed_transport_settings"] = list(self.managed_transport_settings)
        payload["default_transport_settings"] = {
            str(key): value for key, value in self.default_transport_settings
        }
        payload["capabilities"] = list(self.capabilities)
        return payload


class InputBackendDescriptorRegistry:
    """Backend descriptor authority.

    Registering a descriptor changes descriptor truth only.  InputService still
    requires an explicitly bound implementation with the same backend_id before
    execution can occur.
    """

    def __init__(self, descriptors: Iterable[InputBackendDescriptor] = ()) -> None:
        self._descriptors: dict[str, InputBackendDescriptor] = {}
        for descriptor in descriptors:
            self.register(descriptor)

    def register(self, descriptor: InputBackendDescriptor) -> None:
        descriptor.validate()
        backend_id = str(descriptor.backend_id or "").strip()
        if backend_id in self._descriptors:
            raise ValueError(f"duplicate input backend descriptor: {backend_id}")
        self._descriptors[backend_id] = descriptor

    def descriptor(self, backend_id: str) -> InputBackendDescriptor | None:
        return self._descriptors.get(str(backend_id or "").strip())

    def require(self, backend_id: str) -> InputBackendDescriptor:
        descriptor = self.descriptor(backend_id)
        if descriptor is None:
            raise KeyError(f"input backend descriptor not registered: {backend_id!r}")
        return descriptor

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._descriptors))

    def specs(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._descriptors[key].to_spec() for key in sorted(self._descriptors))

    def copy(self) -> "InputBackendDescriptorRegistry":
        return InputBackendDescriptorRegistry(self._descriptors.values())

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "input_backend_descriptor_registry_v0_1",
            "contract": INPUT_BACKEND_REGISTRY_CONTRACT,
            "backend_ids": list(self.ids()),
            "backends": [self._descriptors[key].to_dict() for key in sorted(self._descriptors)],
            "boundaries": {
                "descriptor_authority": True,
                "dispatch_authority": False,
                "backend_selection_authority": False,
                "automatic_backend_selection": False,
                "silent_fallback": False,
            },
        }


def _descriptor(
    backend_id: str,
    label: str,
    description: str,
    supported_actions: tuple[str, ...],
    *,
    managed_transport_settings: tuple[str, ...] = (),
    default_transport_settings: tuple[tuple[str, Any], ...] = (),
    dry_run: bool = False,
    background: bool = False,
    cursor_seized: bool = False,
    requires_admin: bool = False,
    supports_mouse: bool = False,
    supports_keyboard: bool = False,
    supports_drag: bool = False,
    supports_scroll: bool = False,
    supports_text: bool = False,
    supports_hotkey: bool = False,
    supports_window_handle: bool = False,
    requires_foreground: bool = False,
    foreground_policy: str = "none",
    requires_foreground_activation: bool = False,
    actuation_authority_class: str = "",
    actuation_ownership_domain: str = "",
    actuation_target_scope: str = "",
    risk_level: str = "unknown",
) -> InputBackendDescriptor:
    return InputBackendDescriptor(
        backend_id=backend_id,
        label=label,
        description=description,
        supported_actions=supported_actions,
        managed_transport_settings=managed_transport_settings,
        default_transport_settings=default_transport_settings,
        dry_run=dry_run,
        background=background,
        cursor_seized=cursor_seized,
        requires_admin=requires_admin,
        supports_mouse=supports_mouse,
        supports_keyboard=supports_keyboard,
        supports_drag=supports_drag,
        supports_scroll=supports_scroll,
        supports_text=supports_text,
        supports_hotkey=supports_hotkey,
        supports_window_handle=supports_window_handle,
        requires_foreground=requires_foreground,
        foreground_policy=foreground_policy,
        requires_foreground_activation=requires_foreground_activation,
        actuation_authority_class=actuation_authority_class,
        actuation_ownership_domain=actuation_ownership_domain,
        actuation_target_scope=actuation_target_scope,
        risk_level=risk_level,
    )


BUILTIN_INPUT_BACKEND_DESCRIPTORS: tuple[InputBackendDescriptor, ...] = (
    _descriptor(
        "dry_run",
        "Dry-run / 不发送真实输出",
        "Record input requests without sending real keyboard/mouse events.",
        (*BROAD_DESKTOP_ACTIONS, RELATIVE_MOUSE_MOVE),
        dry_run=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=True,
        supports_hotkey=True,
        supports_window_handle=True,
        actuation_authority_class="dry_run",
        actuation_ownership_domain="none",
        actuation_target_scope="none",
        risk_level="safe",
    ),
    _descriptor(
        "foreground_pyautogui",
        "前台物理输入 / 当前前台窗口",
        "Foreground pyautogui backend. Optional dependency; not used by default.",
        (*BROAD_DESKTOP_ACTIONS, RELATIVE_MOUSE_MOVE),
        managed_transport_settings=("post_action_pause_ms", "keyboard_mode", "pointer_mode"),
        default_transport_settings=(("post_action_pause_ms", 0),),
        cursor_seized=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=True,
        supports_hotkey=True,
        requires_foreground=True,
        foreground_policy="current_foreground",
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="foreground_desktop",
        risk_level="foreground_real_input",
    ),
    _descriptor(
        "activate_foreground_pyautogui",
        "前台物理输入 / 必要时激活目标窗口",
        "Activate bound/target foreground window first, then dispatch pyautogui real input.",
        BROAD_DESKTOP_ACTIONS,
        managed_transport_settings=(
            "foreground_activation_mode",
            "foreground_settle_ms",
            "post_action_pause_ms",
        ),
        default_transport_settings=(
            ("foreground_activation_mode", "if_needed"),
            ("foreground_settle_ms", 50),
            ("post_action_pause_ms", 0),
        ),
        cursor_seized=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=True,
        supports_hotkey=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="activate_exact",
        requires_foreground_activation=True,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="activate_then_foreground_real_input",
    ),
    _descriptor(
        "bound_foreground_pyautogui",
        "前台物理输入 / 精确绑定目标后激活（PyAutoGUI）",
        "Resolve bound-window coordinates to screen, activate the bound window, then dispatch foreground pyautogui real input.",
        (*BROAD_DESKTOP_ACTIONS, RELATIVE_MOUSE_MOVE),
        managed_transport_settings=(
            "foreground_activation_mode",
            "foreground_settle_ms",
            "post_action_pause_ms",
        ),
        default_transport_settings=(
            ("foreground_activation_mode", "if_needed"),
            ("foreground_settle_ms", 50),
            ("post_action_pause_ms", 0),
        ),
        cursor_seized=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=True,
        supports_hotkey=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="activate_exact",
        requires_foreground_activation=True,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="bound_activate_then_foreground_real_input",
    ),
    _descriptor(
        "bound_foreground_sendinput_scancode_pyautogui",
        "前台物理输入 / 精确绑定目标（SendInput 键盘与相对转向 + PyAutoGUI 指针）",
        "One exact-window mixed-input backend: keyboard primitives and relative motion use Win32 SendInput, while absolute pointer actions use bound PyAutoGUI. Action-family routing is deterministic inside the backend; there is no fallback or second backend-selection authority.",
        (*BROAD_MOUSE_ACTIONS, RELATIVE_MOUSE_MOVE, *KEYBOARD_PRIMITIVE_ACTIONS),
        managed_transport_settings=(
            "foreground_activation_mode",
            "foreground_settle_ms",
            "post_action_pause_ms",
        ),
        default_transport_settings=(
            ("foreground_activation_mode", "if_needed"),
            ("foreground_settle_ms", 50),
            ("post_action_pause_ms", 0),
        ),
        cursor_seized=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=False,
        supports_hotkey=False,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="activate_exact",
        requires_foreground_activation=True,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="bound_activate_sendinput_scancode_keyboard_pyautogui_pointer_real_input_experimental",
    ),
    _descriptor(
        "bound_foreground_pynput",
        "前台物理输入 / 精确绑定目标后激活（pynput 兼容实验）",
        "Activate the exact bound foreground window, then emit keyboard events through pynput. Experimental compatibility backend; keyboard only.",
        KEYBOARD_PRIMITIVE_ACTIONS,
        managed_transport_settings=(
            "foreground_activation_mode",
            "foreground_settle_ms",
            "post_action_pause_ms",
        ),
        default_transport_settings=(
            ("foreground_activation_mode", "if_needed"),
            ("foreground_settle_ms", 50),
            ("post_action_pause_ms", 0),
        ),
        supports_keyboard=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="activate_exact",
        requires_foreground_activation=True,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="bound_activate_then_foreground_real_input_experimental",
    ),
    _descriptor(
        "bound_foreground_sendinput_scancode",
        "前台物理输入 / 精确绑定目标后激活（Win32 扫描码键盘 + 原生鼠标及相对转向）",
        "Activate the exact bound foreground window, then issue scan-code keys and pointer actions via Win32 SendInput.",
        (*KEYBOARD_PRIMITIVE_ACTIONS, *BROAD_MOUSE_ACTIONS, RELATIVE_MOUSE_MOVE),
        managed_transport_settings=(
            "foreground_activation_mode",
            "foreground_settle_ms",
            "post_action_pause_ms",
        ),
        default_transport_settings=(
            ("foreground_activation_mode", "if_needed"),
            ("foreground_settle_ms", 50),
            ("post_action_pause_ms", 0),
        ),
        supports_mouse=True,
        supports_drag=True,
        supports_scroll=True,
        cursor_seized=True,
        supports_keyboard=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="activate_exact",
        requires_foreground_activation=True,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="bound_activate_then_sendinput_scancode_real_input_experimental",
    ),
    _descriptor(
        "current_foreground_pynput",
        "前台物理输入 / 当前已是目标前台，仅验证（pynput）",
        "Require the exact bound target to already be foreground, then emit keyboard events through pynput without calling any foreground-activation API.",
        KEYBOARD_PRIMITIVE_ACTIONS,
        managed_transport_settings=("post_action_pause_ms",),
        default_transport_settings=(("post_action_pause_ms", 0),),
        supports_keyboard=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="verify_only",
        requires_foreground_activation=False,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="current_foreground_verify_only_pynput_real_input_experimental",
    ),
    _descriptor(
        "current_foreground_pyautogui",
        "前台物理输入 / 当前已是目标前台，仅验证（PyAutoGUI 全输入）",
        "Require the exact bound target to already be foreground, resolve pointer coordinates against that target, then dispatch the full PyAutoGUI desktop action family without calling foreground-activation APIs.",
        (*BROAD_DESKTOP_ACTIONS, RELATIVE_MOUSE_MOVE),
        managed_transport_settings=("post_action_pause_ms", "mouse_click_hold_ms"),
        default_transport_settings=(
            ("post_action_pause_ms", 0),
            ("mouse_click_hold_ms", 50),
        ),
        cursor_seized=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=True,
        supports_hotkey=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="verify_only",
        requires_foreground_activation=False,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="current_foreground_verify_only_pyautogui_real_input",
    ),
    _descriptor(
        "current_foreground_sendinput_scancode",
        "前台物理输入 / 当前已是目标前台，仅验证（Win32 扫描码键盘 + 原生鼠标及相对转向）",
        "Require the exact bound target to already be foreground, then issue scan-code keys and pointer actions via Win32 SendInput without calling any foreground-activation API.",
        (*KEYBOARD_PRIMITIVE_ACTIONS, *BROAD_MOUSE_ACTIONS, RELATIVE_MOUSE_MOVE),
        managed_transport_settings=("post_action_pause_ms",),
        default_transport_settings=(("post_action_pause_ms", 0),),
        supports_mouse=True,
        supports_drag=True,
        supports_scroll=True,
        cursor_seized=True,
        supports_keyboard=True,
        supports_window_handle=True,
        requires_foreground=True,
        foreground_policy="verify_only",
        requires_foreground_activation=False,
        actuation_authority_class="foreground_physical",
        actuation_ownership_domain="physical_hid",
        actuation_target_scope="exact_window",
        risk_level="current_foreground_verify_only_sendinput_scancode_real_input_experimental",
    ),
    _descriptor(
        "targeted_win32_message",
        "Win32 后台消息 / exact-window",
        "Exact-HWND background Win32 window-message backend. Does not seize cursor or foreground.",
        TARGETED_WIN32_ACTIONS,
        managed_transport_settings=("message_timeout_ms",),
        default_transport_settings=(("message_timeout_ms", 250),),
        background=True,
        supports_mouse=True,
        supports_keyboard=True,
        supports_drag=True,
        supports_scroll=True,
        supports_text=True,
        supports_window_handle=True,
        actuation_authority_class="targeted_os",
        actuation_ownership_domain="exact_window",
        actuation_target_scope="exact_window",
        risk_level="targeted_background_window_message",
    ),
    _descriptor(
        "windows_ui_automation",
        "Windows UI Automation / exact-window",
        "Exact-window Windows UI Automation background provider. Maps an authoritative mouse_click ActionTarget to UIA InvokePattern without moving the physical cursor or foregrounding the target.",
        ("mouse_click",),
        background=True,
        supports_mouse=True,
        supports_window_handle=True,
        actuation_authority_class="targeted_os",
        actuation_ownership_domain="exact_window",
        actuation_target_scope="exact_window",
        risk_level="targeted_os_real_input",
    ),
    _descriptor(
        "external_native_capability",
        "外部原生能力 / Plugin · MCP adapter",
        "Invoke one exact host-admitted external capability through the process-isolated ExternalIntegrationHost. Never falls back to OS/HID input.",
        (EXTERNAL_NATIVE_INVOKE_ACTION,),
        managed_transport_settings=("provider_id", "capability_id", "timeout_ms"),
        default_transport_settings=(("timeout_ms", 30000),),
        background=True,
        actuation_authority_class="external_native",
        actuation_ownership_domain="external_capability",
        actuation_target_scope="external_capability",
        risk_level="controlled_external_side_effect",
    ),
)


_DEFAULT_INPUT_BACKEND_DESCRIPTOR_REGISTRY = InputBackendDescriptorRegistry(
    BUILTIN_INPUT_BACKEND_DESCRIPTORS
)


def default_input_backend_descriptor_registry() -> InputBackendDescriptorRegistry:
    return _DEFAULT_INPUT_BACKEND_DESCRIPTOR_REGISTRY


def create_input_backend_descriptor_registry() -> InputBackendDescriptorRegistry:
    return _DEFAULT_INPUT_BACKEND_DESCRIPTOR_REGISTRY.copy()


__all__ = [
    "BROAD_DESKTOP_ACTIONS",
    "BROAD_KEYBOARD_ACTIONS",
    "BROAD_MOUSE_ACTIONS",
    "BUILTIN_INPUT_BACKEND_DESCRIPTORS",
    "EXTERNAL_NATIVE_INVOKE_ACTION",
    "INPUT_BACKEND_DESCRIPTOR_SCHEMA",
    "INPUT_BACKEND_REGISTRY_CONTRACT",
    "InputBackendDescriptor",
    "InputBackendDescriptorRegistry",
    "KEYBOARD_PRIMITIVE_ACTIONS",
    "OUTPUT_BACKEND_SPEC_SCHEMA",
    "TARGETED_WIN32_ACTIONS",
    "create_input_backend_descriptor_registry",
    "default_input_backend_descriptor_registry",
]
