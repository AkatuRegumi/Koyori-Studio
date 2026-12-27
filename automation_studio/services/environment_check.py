from __future__ import annotations

from dataclasses import dataclass
import importlib
import platform
import sys
from typing import Iterable


@dataclass
class DependencyCheck:
    name: str
    import_name: str
    required: bool
    ok: bool
    version: str = ""
    error: str = ""
    install_hint: str = ""


@dataclass
class EnvironmentCheckResult:
    ok: bool
    python_executable: str
    python_version: str
    platform_text: str
    dependencies: list[DependencyCheck]

    def to_text(self) -> str:
        lines: list[str] = [
            "环境检测",
            "",
            f"Python      : {self.python_version}",
            f"Executable  : {self.python_executable}",
            f"Platform    : {self.platform_text}",
            "",
            f"总体状态    : {'通过' if self.ok else '存在问题'}",
            "",
            "依赖检查",
        ]
        for dep in self.dependencies:
            mark = "OK" if dep.ok else ("缺失" if dep.required else "可选缺失")
            req = "必需" if dep.required else "可选"
            version = f"  version={dep.version}" if dep.version else ""
            lines.append(f"  · {dep.name:<16} [{req}] {mark}{version}")
            if dep.error:
                lines.append(f"    error: {dep.error}")
            if dep.install_hint and not dep.ok:
                lines.append(f"    install: {dep.install_hint}")
        lines.extend([
            "",
            "常用安装命令",
            "  一键部署/补齐基础环境：运行根目录 setup_environment.bat",
            f"  手动补齐依赖：{self.python_executable} -m pip install -r requirements_qt.txt",
            f"  可选外部 Agent MCP 网关：{self.python_executable} -m pip install -r requirements_mcp_adapter.txt",
            "",
            "说明",
            "  · PySide6 / Pillow / numpy / jsonschema：Koyori Home 与蓝图校验必需。",
            "  · mss / windows-capture / opencv-python：桌面与窗口画面采集、模板识别需要。",
            "  · pyautogui：前台真实键鼠输入后端需要。",
            "  · websockets / SpoutGL：VTube Studio 活体驱动与透明桌宠可选。",
            "  · mcp：外部 Agent（如 DeepSeek DSH）接入 MCP 网关可选。",
            "  · 如果这里通过但 Qt Shell 里仍缺依赖，请确认启动脚本使用的是同一个 Python executable。",
        ])
        return "\n".join(lines)


def _get_version(module: object) -> str:
    for attr in ("__version__", "VERSION", "version"):
        value = getattr(module, attr, None)
        if value:
            try:
                return str(value)
            except Exception:
                return ""
    return ""


def _check_one(name: str, import_name: str, required: bool, install_hint: str) -> DependencyCheck:
    try:
        module = importlib.import_module(import_name)
        return DependencyCheck(
            name=name,
            import_name=import_name,
            required=required,
            ok=True,
            version=_get_version(module),
            install_hint=install_hint,
        )
    except Exception as exc:
        return DependencyCheck(
            name=name,
            import_name=import_name,
            required=required,
            ok=False,
            error=str(exc),
            install_hint=install_hint,
        )


def run_environment_check() -> EnvironmentCheckResult:
    deps = [
        _check_one("PySide6", "PySide6", True, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("Pillow", "PIL", True, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("numpy", "numpy", True, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("jsonschema", "jsonschema", True, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("mss", "mss", False, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("windows-capture", "windows_capture", False, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("opencv-python", "cv2", False, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("pyautogui", "pyautogui", False, f"{sys.executable} -m pip install -r requirements_qt.txt"),
        _check_one("websockets", "websockets", False, f"{sys.executable} -m pip install websockets"),
        *(
            [_check_one("SpoutGL", "SpoutGL", False, f"{sys.executable} -m pip install SpoutGL==0.1.2")]
            if sys.platform == "win32"
            else []
        ),
        _check_one("mcp", "mcp", False, f"{sys.executable} -m pip install -r requirements_mcp_adapter.txt"),
    ]
    ok = all(dep.ok for dep in deps if dep.required)
    return EnvironmentCheckResult(
        ok=ok,
        python_executable=sys.executable,
        python_version=sys.version.replace("\n", " "),
        platform_text=platform.platform(),
        dependencies=deps,
    )
