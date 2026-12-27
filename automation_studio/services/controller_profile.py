from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ControllerProfile:
    """Future-facing capture/input profile for Controller-style settings."""

    name: str = "default"
    capture_backend: str = "screen_qt"
    input_backend: str = "foreground_sendinput"
    target_hwnd: int | None = None
    coordinate_space: str = "screen"
    options: dict[str, Any] = field(default_factory=dict)

    def summary_lines(self) -> list[str]:
        lines = [
            f"名称      : {self.name}",
            f"截图后端  : {self.capture_backend}",
            f"输入后端  : {self.input_backend}",
            f"坐标空间  : {self.coordinate_space}",
        ]
        if self.target_hwnd is not None:
            lines.append(f"目标 HWND : 0x{int(self.target_hwnd):X}")
        if self.options:
            lines.append("选项")
            for key, value in sorted(self.options.items()):
                lines.append(f"  · {key}: {value}")
        return lines
