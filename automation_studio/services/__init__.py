"""Host capability services used by Automation Studio product/runtime boundaries.

These modules provide typed technical capabilities such as window discovery,
input transport, target resolution and image I/O. They do not own Blueprint
orchestration, RuntimePlan scheduling, Runner authority, or product business flow.
Canonical product execution may materialize/admit these services through the
existing Saved Blueprint v2 -> RuntimePlan -> unique Runner path; Qt preview/editing
surfaces may also consume appropriate read-only helpers without becoming a second
runtime authority.
"""

from .window_service import WindowInfo, WindowService
from .controller_profile import ControllerProfile
from .input_service import InputRequest, InputResult, InputService
from .action_target_resolver import ActionTargetResolver, ActionTargetResult
from .opencv_image_io import OPENCV_UNICODE_IMAGE_IO_CONTRACT, decode_cv_image_file, encode_cv_image_file

__all__ = [
    "WindowInfo",
    "WindowService",
    "ControllerProfile",
    "InputRequest",
    "InputResult",
    "InputService",
    "ActionTargetResolver",
    "ActionTargetResult",
    "OPENCV_UNICODE_IMAGE_IO_CONTRACT",
    "decode_cv_image_file",
    "encode_cv_image_file",
]
