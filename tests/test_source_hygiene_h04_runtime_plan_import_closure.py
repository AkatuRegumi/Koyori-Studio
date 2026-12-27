from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

from automation_studio.runtime_plan.compat_exports import (
    LAZY_COMPAT_EXPORTS,
    LAZY_COMPAT_MODULES,
)
from automation_studio.runtime_plan.package_exports import PACKAGE_EXPORT_OWNERS


ROOT = Path(__file__).resolve().parents[1]


def _run_fresh_python(source: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", source],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def test_h04_normal_compiler_import_does_not_eagerly_load_historical_tooling() -> None:
    modules = sorted(LAZY_COMPAT_MODULES)
    source = (
        "import sys\n"
        "import automation_studio.runtime_plan.compiler\n"
        f"targets = {modules!r}\n"
        "loaded = sorted(name for name in targets if name in sys.modules)\n"
        "assert not loaded, loaded\n"
    )
    result = _run_fresh_python(source)

    assert result.returncode == 0, result.stdout + result.stderr


def test_h04_package_root_canonical_exports_resolve_lazily() -> None:
    representatives = [
        ("compile_blueprint_v2_to_runtime_plan", "automation_studio.runtime_plan.compiler"),
        ("RuntimePlan", "automation_studio.runtime_plan.models"),
        ("run_minimal_runtime_plan", "automation_studio.runtime_plan.runner"),
        ("analyze_runtime_service_requirements", "automation_studio.runtime_plan.service_requirements"),
        ("FrameSnapshot", "automation_studio.runtime_plan.capture_contract"),
    ]
    source = (
        "import sys\n"
        "import automation_studio.runtime_plan as rp\n"
        f"items = {representatives!r}\n"
        "initial = {module: (module in sys.modules) for _symbol, module in items}\n"
        "assert not any(initial.values()), initial\n"
        "for symbol, module in items:\n"
        "    value = getattr(rp, symbol)\n"
        "    assert value is not None, symbol\n"
        "    assert module in sys.modules, (symbol, module)\n"
    )
    result = _run_fresh_python(source)

    assert result.returncode == 0, result.stdout + result.stderr


def test_h04_package_root_compatibility_exports_resolve_lazily() -> None:
    representatives = [
        (
            "run_subblueprint_call_frame_dry_run",
            "automation_studio.subblueprint_call_frame_dry_run",
        ),
        (
            "run_subblueprint_recursive_dry_run",
            "automation_studio.subblueprint_recursive_dry_run",
        ),
        (
            "build_screen_mss_headless_capture_smoke",
            "automation_studio.runtime_plan.headless_screen_capture",
        ),
        (
            "build_gated_headless_template_runtime_smoke",
            "automation_studio.runtime_plan.headless_template_runtime",
        ),
        (
            "build_detection_bus_monitor_multi_template_shadow_route_decision",
            "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        ),
        (
            "build_detection_bus_monitor_wait_event_shadow_route_decision",
            "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        ),
        (
            "build_detection_bus_monitor_wait_event_shadow_route_safety",
            "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        ),
        (
            "build_detection_bus_monitor_wait_event_promotion_readiness",
            "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        ),
    ]
    source = (
        "import sys\n"
        "import automation_studio.runtime_plan as rp\n"
        f"items = {representatives!r}\n"
        "initial = {module: (module in sys.modules) for _symbol, module in items}\n"
        "assert not any(initial.values()), initial\n"
        "for symbol, module in items:\n"
        "    value = getattr(rp, symbol)\n"
        "    assert value is not None, symbol\n"
        "    assert module in sys.modules, (symbol, module)\n"
    )
    result = _run_fresh_python(source)

    assert result.returncode == 0, result.stdout + result.stderr


def test_h04_current_repository_has_no_product_consumer_of_lazy_package_root_exports() -> None:
    lazy_names = set(LAZY_COMPAT_EXPORTS)
    consumers: list[tuple[str, str]] = []
    paths = list((ROOT / "automation_studio").rglob("*.py"))
    paths += list((ROOT / "tests").rglob("*.py"))
    paths.append(ROOT / "main.py")

    this_file = Path(__file__).resolve()
    for path in paths:
        path = path.resolve()
        if path == this_file:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.module != "automation_studio.runtime_plan":
                continue
            for alias in node.names:
                if alias.name in lazy_names or alias.name == "*":
                    consumers.append((str(path.relative_to(ROOT)), alias.name))

    assert consumers == [], consumers


def test_h04_compatibility_table_is_explicit_and_points_to_historical_modules_only() -> None:
    assert LAZY_COMPAT_EXPORTS
    assert LAZY_COMPAT_MODULES
    assert all(name for name in LAZY_COMPAT_EXPORTS)
    assert all(module.startswith("automation_studio.") for module in LAZY_COMPAT_MODULES)
    assert "automation_studio.runtime_plan.compiler" not in LAZY_COMPAT_MODULES
    assert "automation_studio.runtime_plan.runner" not in LAZY_COMPAT_MODULES
    assert PACKAGE_EXPORT_OWNERS["compile_blueprint_v2_to_runtime_plan"] == (
        "automation_studio.runtime_plan.compiler"
    )
    assert PACKAGE_EXPORT_OWNERS["run_minimal_runtime_plan"] == (
        "automation_studio.runtime_plan.runner"
    )
