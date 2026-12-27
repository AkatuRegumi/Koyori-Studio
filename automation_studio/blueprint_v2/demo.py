from __future__ import annotations

from .models import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Watcher, Position
from automation_studio.project_editing_identity import materialize_project_editing_identity


def make_yolo_runtime_foundation_demo_project() -> BlueprintV2Project:
    """V4.36.5 demo: explicit model + bounded region -> injected YOLO backend -> read-only result."""
    return BlueprintV2Project(
        name="V4.36.5 YOLO Runtime Foundation Demo",
        entry_node="start",
        settings={
            "description": "Explicit YOLO model, bounded region and capture source compile to yolo_detect. Runtime is default-off, host-injected and read-only.",
            "yolo_runtime_foundation": True,
            "event_ttl_ms": 1000,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 240), {"source": "screen"}),
            BlueprintV2Node("yolo_region", "resource.region", "YOLO 检测区域", Position(0, 420), {"x": 100, "y": 100, "width": 640, "height": 360, "space": "screen"}),
            BlueprintV2Node("yolo_model", "resource.yolo_model", "YOLO 模型", Position(0, 600), {"path": "models/demo.onnx", "backend_id": "host", "device": "auto", "labels": ["target"]}),
            BlueprintV2Node(
                "yolo_detect",
                "vision.yolo_detect",
                "YOLO 目标检测",
                Position(420, 0),
                {
                    "backend_id": "host",
                    "confidence_threshold": 0.5,
                    "iou_threshold": 0.45,
                    "class_filter": ["target"],
                    "max_detections": 20,
                    "selection_mode": "best_confidence",
                    "coordinate_space": "screen",
                    "mock_ok": True,
                    "mock_label": "target",
                    "mock_class_id": 0,
                    "mock_confidence": 0.95,
                    "mock_x": 24,
                    "mock_y": 30,
                    "mock_width": 120,
                    "mock_height": 80,
                },
            ),
            BlueprintV2Node("log_match", "core.log", "日志：YOLO 命中", Position(900, -80), {"message": "YOLO detection matched"}),
            BlueprintV2Node("log_no_match", "core.log", "日志：YOLO 未命中/后端失败", Position(900, 140), {"message": "YOLO detection not matched or backend failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_yolo", "exec", "start", "success", "yolo_detect", "exec_in"),
            BlueprintV2Edge("e_model_yolo", "resource", "yolo_model", "model", "yolo_detect", "model"),
            BlueprintV2Edge("e_region_yolo", "resource", "yolo_region", "region", "yolo_detect", "region"),
            BlueprintV2Edge("e_capture_yolo", "resource", "cap_screen", "capture_source", "yolo_detect", "capture_source"),
            BlueprintV2Edge("e_yolo_success", "exec", "yolo_detect", "success", "log_match", "exec_in"),
            BlueprintV2Edge("e_yolo_failure", "exec", "yolo_detect", "failure", "log_no_match", "exec_in"),
        ],
    )


def make_yolo_watcher_monitor_limited_demo_project(*, global_watcher: bool = False) -> BlueprintV2Project:
    """V4.36.7 demo: explicit YOLO watcher -> monitor.poll_once / run-owned Global Watcher."""
    nodes = [
        BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
        BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 260), {"source": "screen"}),
        BlueprintV2Node("yolo_region", "resource.region", "YOLO Watcher 区域", Position(0, 440), {"x": 100, "y": 100, "width": 640, "height": 360, "space": "screen"}),
        BlueprintV2Node("yolo_model", "resource.yolo_model", "YOLO 模型", Position(0, 620), {"path": "models/demo.onnx", "backend_id": "host", "device": "auto", "labels": ["target"]}),
        BlueprintV2Node(
            "yolo_watcher",
            "watcher.yolo_detect",
            "Watcher YOLO 目标观察",
            Position(420, 40),
            {
                "backend_id": "host",
                "confidence_threshold": 0.5,
                "iou_threshold": 0.45,
                "class_filter": ["target"],
                "max_detections": 20,
                "selection_mode": "best_confidence",
                "coordinate_space": "screen",
                "watcher_name": "yolo_detect_watcher",
                "scope": "",
                "scope_policy": "explicit_or_any",
                "stable_hits": 1,
                "timeout": 0.0,
                "interval": 0.0,
                "cooldown": 0.0,
                "rearm_on_disappear": True,
                "mock_ok": True,
                "mock_label": "target",
                "mock_class_id": 0,
                "mock_confidence": 0.95,
                "mock_x": 24,
                "mock_y": 30,
                "mock_width": 120,
                "mock_height": 80,
            },
        ),
        BlueprintV2Node("monitor", "monitor.poll_once", "Monitor 单次消费 YOLO Watcher", Position(820, 40), {"monitor_name": "yolo_watcher_monitor", "max_age_ms": 1000}),
        BlueprintV2Node("log_event", "core.log", "日志：YOLO Watcher 命中", Position(1200, -40), {"message": "YOLO Watcher / Monitor matched"}),
        BlueprintV2Node("log_no_event", "core.log", "日志：YOLO Watcher 未命中", Position(1200, 180), {"message": "YOLO Watcher / Monitor no event"}),
    ]
    edges = [
        BlueprintV2Edge("e_model_yolo_watcher", "resource", "yolo_model", "model", "yolo_watcher", "model"),
        BlueprintV2Edge("e_region_yolo_watcher", "resource", "yolo_region", "region", "yolo_watcher", "region"),
        BlueprintV2Edge("e_capture_yolo_watcher", "resource", "cap_screen", "capture_source", "yolo_watcher", "capture_source"),
    ]
    watchers: list[BlueprintV2Watcher] = []
    settings = {
        "description": "V4.36.7 read-only YOLO Watcher / Monitor limited enablement demo.",
        "event_ttl_ms": 1000,
        "global_watcher_scheduler_enabled": bool(global_watcher),
    }
    if global_watcher:
        nodes.extend([
            BlueprintV2Node("wait", "core.wait", "等待 Global YOLO Watcher", Position(380, -180), {"seconds": 0.2}),
            BlueprintV2Node("log_normal", "core.log", "日志：普通路径", Position(820, -180), {"message": "normal path"}),
        ])
        edges.extend([
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait", "exec_in"),
            BlueprintV2Edge("e_wait_normal", "exec", "wait", "success", "log_normal", "exec_in"),
        ])
        watchers.append(BlueprintV2Watcher(
            id="global_yolo_watcher",
            name="Global YOLO Watcher",
            watch_node="yolo_watcher",
            action="jump",
            target_node="log_event",
            enabled=True,
            priority=80,
            scope="global",
            interval_ms=50,
            stable_hits=1,
            cooldown_ms=1000,
            rearm_on_disappear=True,
            max_event_age_ms=1000,
            startup_policy="with_run",
        ))
    else:
        edges.extend([
            BlueprintV2Edge("e_start_yolo_watcher", "exec", "start", "success", "yolo_watcher", "exec_in"),
            BlueprintV2Edge("e_yolo_watcher_monitor", "exec", "yolo_watcher", "success", "monitor", "exec_in"),
            BlueprintV2Edge("e_yolo_watcher_failure", "exec", "yolo_watcher", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_yolo_watcher_result_monitor", "data", "yolo_watcher", "result", "monitor", "watcher_result"),
            BlueprintV2Edge("e_monitor_event", "exec", "monitor", "event", "log_event", "exec_in"),
            BlueprintV2Edge("e_monitor_no_event", "exec", "monitor", "no_event", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_monitor_failure", "exec", "monitor", "failure", "log_no_event", "exec_in"),
        ])
    return BlueprintV2Project(
        name="V4.36.7 YOLO Watcher Monitor Limited Demo" + (" (Global)" if global_watcher else ""),
        entry_node="start",
        settings=settings,
        nodes=nodes,
        edges=edges,
        watchers=watchers,
    )


def make_ocr_runtime_foundation_demo_project() -> BlueprintV2Project:
    """V4.36.2 demo: explicit region -> host OCR adapter -> read-only result / preview."""
    return BlueprintV2Project(
        name="V4.36.2 OCR Host Backend Adapter / UI Preview Demo",
        entry_node="start",
        settings={
            "description": "Explicit OCR region and capture source compile to ocr_read. V4.36.2 resolves only available real host adapters, supports manual UI preview, and keeps Runtime OCR default-off/read-only.",
            "ocr_runtime_foundation": True,
            "ocr_host_backend_adapter": True,
            "ocr_ui_preview": True,
            "event_ttl_ms": 1000,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("ocr_region", "resource.region", "OCR 区域", Position(0, 400), {"x": 100, "y": 100, "width": 320, "height": 80, "space": "screen"}),
            BlueprintV2Node(
                "ocr_read",
                "vision.ocr_read",
                "OCR 文字识别",
                Position(380, 0),
                {
                    "backend_id": "auto",
                    "languages": "eng",
                    "match_mode": "contains",
                    "expected_text": "Automation",
                    "case_sensitive": False,
                    "min_confidence": 0.5,
                    "max_chars": 4096,
                    "coordinate_space": "screen",
                    "backend_timeout_ms": 10000,
                    "tesseract_psm": 6,
                    "mock_ok": True,
                    "mock_text": "Automation Studio OCR",
                    "mock_confidence": 0.98,
                },
            ),
            BlueprintV2Node("log_match", "core.log", "日志：文本命中", Position(820, -80), {"message": "OCR text condition matched"}),
            BlueprintV2Node("log_no_match", "core.log", "日志：未命中/后端失败", Position(820, 120), {"message": "OCR text condition not matched or backend failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_ocr", "exec", "start", "success", "ocr_read", "exec_in"),
            BlueprintV2Edge("e_region_ocr", "resource", "ocr_region", "region", "ocr_read", "region"),
            BlueprintV2Edge("e_capture_ocr", "resource", "cap_screen", "capture_source", "ocr_read", "capture_source"),
            BlueprintV2Edge("e_ocr_success", "exec", "ocr_read", "success", "log_match", "exec_in"),
            BlueprintV2Edge("e_ocr_failure", "exec", "ocr_read", "failure", "log_no_match", "exec_in"),
        ],
    )


def make_ocr_watcher_monitor_limited_demo_project(*, global_watcher: bool = False) -> BlueprintV2Project:
    """V4.36.3 demo: explicit OCR watcher -> monitor.poll_once / Global Watcher."""
    nodes = [
        BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
        BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 260), {"source": "screen"}),
        BlueprintV2Node("ocr_region", "resource.region", "OCR Watcher 区域", Position(0, 440), {"x": 100, "y": 100, "width": 360, "height": 100, "space": "screen"}),
        BlueprintV2Node(
            "ocr_watcher",
            "watcher.ocr_text",
            "Watcher OCR 文字观察",
            Position(380, 40),
            {
                "backend_id": "auto",
                "languages": "eng",
                "match_mode": "contains",
                "expected_text": "Automation",
                "case_sensitive": False,
                "min_confidence": 0.5,
                "max_chars": 4096,
                "coordinate_space": "screen",
                "backend_timeout_ms": 10000,
                "tesseract_psm": 6,
                "watcher_name": "ocr_text_watcher",
                "scope": "",
                "scope_policy": "explicit_or_any",
                "stable_hits": 1,
                "timeout": 0.0,
                "interval": 0.0,
                "cooldown": 0.0,
                "rearm_on_disappear": True,
                "mock_ok": True,
                "mock_text": "Automation Studio OCR Watcher",
                "mock_confidence": 0.98,
            },
        ),
        BlueprintV2Node("monitor", "monitor.poll_once", "Monitor 单次消费 OCR Watcher", Position(780, 40), {"monitor_name": "ocr_watcher_monitor", "max_age_ms": 1000}),
        BlueprintV2Node("log_event", "core.log", "日志：OCR Watcher 命中", Position(1160, -40), {"message": "OCR Watcher / Monitor matched"}),
        BlueprintV2Node("log_no_event", "core.log", "日志：OCR Watcher 未命中", Position(1160, 180), {"message": "OCR Watcher / Monitor no event"}),
    ]
    edges = [
        BlueprintV2Edge("e_region_ocr_watcher", "resource", "ocr_region", "region", "ocr_watcher", "region"),
        BlueprintV2Edge("e_capture_ocr_watcher", "resource", "cap_screen", "capture_source", "ocr_watcher", "capture_source"),
    ]
    watchers: list[BlueprintV2Watcher] = []
    settings = {
        "description": "V4.36.3 read-only OCR Watcher / Monitor limited enablement demo.",
        "event_ttl_ms": 1000,
        "global_watcher_scheduler_enabled": bool(global_watcher),
    }
    if global_watcher:
        nodes.extend([
            BlueprintV2Node("wait", "core.wait", "等待 Global OCR Watcher", Position(360, -180), {"seconds": 0.2}),
            BlueprintV2Node("log_normal", "core.log", "日志：普通路径", Position(780, -180), {"message": "normal path"}),
        ])
        edges.extend([
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait", "exec_in"),
            BlueprintV2Edge("e_wait_normal", "exec", "wait", "success", "log_normal", "exec_in"),
        ])
        watchers.append(BlueprintV2Watcher(
            id="global_ocr_watcher",
            name="Global OCR Watcher",
            watch_node="ocr_watcher",
            action="jump",
            target_node="log_event",
            enabled=True,
            priority=80,
            scope="global",
            interval_ms=50,
            stable_hits=1,
            cooldown_ms=1000,
            rearm_on_disappear=True,
            max_event_age_ms=1000,
            startup_policy="with_run",
        ))
    else:
        edges.extend([
            BlueprintV2Edge("e_start_ocr_watcher", "exec", "start", "success", "ocr_watcher", "exec_in"),
            BlueprintV2Edge("e_ocr_watcher_monitor", "exec", "ocr_watcher", "success", "monitor", "exec_in"),
            BlueprintV2Edge("e_ocr_watcher_failure", "exec", "ocr_watcher", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_ocr_watcher_result_monitor", "data", "ocr_watcher", "result", "monitor", "watcher_result"),
            BlueprintV2Edge("e_monitor_event", "exec", "monitor", "event", "log_event", "exec_in"),
            BlueprintV2Edge("e_monitor_no_event", "exec", "monitor", "no_event", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_monitor_failure", "exec", "monitor", "failure", "log_no_event", "exec_in"),
        ])
    return BlueprintV2Project(
        name="V4.36.3 OCR Watcher Monitor Limited Demo" + (" (Global)" if global_watcher else ""),
        entry_node="start",
        settings=settings,
        nodes=nodes,
        edges=edges,
        watchers=watchers,
    )


def make_headless_wait_multi_color_action_target_demo_project() -> BlueprintV2Project:
    """V4.23.3 demo: wait_multi_color_match polls until all configured color points match, then clicks anchor in dry-run."""
    return BlueprintV2Project(
        name="V4.23.3 Headless WaitMultiColorMatch ActionTarget Polling Demo",
        entry_node="start",
        settings={"description": "Headless wait_multi_color_match polls synthetic frames until all configured screen color points match, then routes the first point/anchor to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集", Position(0, 400), {"space": "screen", "points": _headless_multi_color_points(False)}),
            BlueprintV2Node("wait_multi_color_match", "vision.wait_multi_color_match", "Headless 等待多颜色点", Position(320, 0), {"threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait_multi_color", "target.from_recognition", "等待多颜色转目标", Position(820, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1240, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1540, 0), {"message": "headless wait_multi_color_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(820, 180), {"message": "headless wait_multi_color_match action target dry-run failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_multi_color", "exec", "start", "success", "wait_multi_color_match", "exec_in"),
            BlueprintV2Edge("e_capture_wait_multi_color", "resource", "cap_screen", "capture_source", "wait_multi_color_match", "capture_source"),
            BlueprintV2Edge("e_colors_wait_multi_color", "resource", "colors", "color_points", "wait_multi_color_match", "color_points"),
            BlueprintV2Edge("e_wait_multi_color_success_target", "exec", "wait_multi_color_match", "success", "target_from_wait_multi_color", "exec_in"),
            BlueprintV2Edge("e_wait_multi_color_failure_log", "exec", "wait_multi_color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_wait_multi_color_result_target", "data", "wait_multi_color_match", "result", "target_from_wait_multi_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_multi_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_wait_multi_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_multi_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_wait_multi_color_action_target_timeout_demo_project() -> BlueprintV2Project:
    """V4.23.3 demo: wait_multi_color_match timeout must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.23.3 Headless WaitMultiColorMatch Timeout Safety Demo",
        entry_node="start",
        settings={"description": "Headless wait_multi_color_match timeout is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集 Timeout", Position(0, 400), {"space": "screen", "points": _headless_multi_color_points(False)}),
            BlueprintV2Node("wait_multi_color_match", "vision.wait_multi_color_match", "Headless 等待多颜色 Timeout", Position(320, 0), {"threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait_multi_color", "target.from_recognition", "Timeout 转目标安全门", Position(820, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1240, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1240, 120), {"message": "headless wait_multi_color_match timeout safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1540, -120), {"message": "UNSAFE: wait multi-color timeout generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_multi_color", "exec", "start", "success", "wait_multi_color_match", "exec_in"),
            BlueprintV2Edge("e_capture_wait_multi_color", "resource", "cap_screen", "capture_source", "wait_multi_color_match", "capture_source"),
            BlueprintV2Edge("e_colors_wait_multi_color", "resource", "colors", "color_points", "wait_multi_color_match", "color_points"),
            BlueprintV2Edge("e_wait_multi_color_success_target", "exec", "wait_multi_color_match", "success", "target_from_wait_multi_color", "exec_in"),
            BlueprintV2Edge("e_wait_multi_color_failure_target", "exec", "wait_multi_color_match", "failure", "target_from_wait_multi_color", "exec_in"),
            BlueprintV2Edge("e_wait_multi_color_result_target", "data", "wait_multi_color_match", "result", "target_from_wait_multi_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_multi_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_wait_multi_color", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_multi_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )




def make_watcher_template_headless_action_target_demo_project() -> BlueprintV2Project:
    """V4.25.3 demo: watcher.template_match routes through headless template runtime into monitor/ActionTarget dry-run.

    This remains a prototype route: only watcher.template_match is enabled and
    real input stays disabled. Event lifecycle stale/scope guards are verified by
    the dedicated CLI report before further watcher families are migrated.
    """
    return BlueprintV2Project(
        name="V4.25.3 Watcher TemplateMatch Headless ActionTarget Routing Demo",
        entry_node="start",
        settings={"description": "Watcher template_match headless routing prototype: watcher -> monitor.poll_once -> target.from_watcher_event -> input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("template_asset", "resource.template_image", "Watcher 模板资源", Position(0, 400), {"path": "assets/watcher_template_headless_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("watch_template", "watcher.template_match", "Headless Watcher 模板观察", Position(360, 0), {"watcher_name": "headless_template_watcher", "threshold": 0.85, "coordinate_space": "screen", "stable_hits": 1, "timeout": 0.0, "interval": 0.0}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次消费", Position(760, 0), {"monitor_name": "headless_template_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 事件转目标", Position(1120, 0), {"watcher_name": "headless_template_watcher", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1480, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1800, 0), {"message": "watcher template headless action target dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：无事件/安全", Position(1120, 180), {"message": "watcher template headless route safe path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_screen", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_monitor", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_safe", "exec", "watch_template", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_watch_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_monitor_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_safe", "exec", "monitor_poll", "no_event", "log_safe", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )




def make_bound_window_watcher_template_headless_action_target_demo_project() -> BlueprintV2Project:
    """V4.28.2 demo: synthetic bound-window FrameSnapshot routes watcher.template_match to screen ActionTarget dry-run."""
    return BlueprintV2Project(
        name="V4.28.2 Bound-window Watcher Template Headless ActionTarget Routing Demo",
        entry_node="start",
        settings={
            "description": "Synthetic bound-window FrameSnapshot -> watcher.template_match -> monitor.poll_once -> target.from_watcher_event -> input.click_target dry-run.",
            "bound_window_headless_routing": True,
            "real_capture": False,
            "real_input": False,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_bound", "resource.capture_source", "截图源：bound_mss", Position(0, 220), {"source": "bound_mss"}),
            BlueprintV2Node("template_asset", "resource.template_image", "绑定窗口模板资源", Position(0, 400), {"path": "assets/bound_window_watcher_template_headless_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("watch_template", "watcher.template_match", "绑定窗口 Headless Watcher", Position(360, 0), {"watcher_name": "bound_window_template_watcher", "threshold": 0.85, "coordinate_space": "screen", "stable_hits": 1, "timeout": 0.0, "interval": 0.0}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次消费", Position(760, 0), {"monitor_name": "bound_window_template_monitor", "max_age_ms": 500}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "绑定窗口事件转屏幕目标", Position(1120, 0), {"watcher_name": "bound_window_template_watcher", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1480, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1800, 0), {"message": "bound-window watcher template headless ActionTarget dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1120, 180), {"message": "bound-window watcher template route produced no consumable event"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_bound", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_monitor", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_safe", "exec", "watch_template", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_watch_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_monitor_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_safe", "exec", "monitor_poll", "no_event", "log_safe", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_controlled_bound_window_real_click_demo_project() -> BlueprintV2Project:
    """V4.29.1 UI demo for one explicitly authorized bound-window real click.

    The project remains dry-run unless the user selects
    bound_foreground_pyautogui, checks the real-input box, binds a window and
    accepts the second confirmation dialog.  Even then, the runtime gate allows
    at most one left click from a fresh watcher.template_match event.
    """
    return BlueprintV2Project(
        name="V4.29.1 Controlled Bound-window click_target Real-input Demo",
        entry_node="start",
        settings={
            "description": "Real bound-window capture -> watcher.template_match -> monitor.poll_once -> target.from_watcher_event -> one guarded input.click_target.",
            "controlled_real_input_prototype": True,
            "real_capture": True,
            "real_input_default": False,
            "event_max_age_ms": 500,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_bound", "resource.capture_source", "真实截图源：bound_mss", Position(0, 220), {"source": "bound_mss"}),
            BlueprintV2Node("template_asset", "resource.template_image", "请替换为目标模板", Position(0, 400), {"path": "assets/controlled_bound_window_click_template.png", "threshold": 0.90}),
            BlueprintV2Node("watch_template", "watcher.template_match", "真实绑定窗口 Watcher", Position(360, 0), {"watcher_name": "controlled_bound_window_click_watcher", "threshold": 0.90, "coordinate_space": "window_client", "stable_hits": 1, "scope": ""}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 新鲜事件门", Position(760, 0), {"monitor_name": "controlled_bound_window_click_monitor", "max_age_ms": 500}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 事件转目标", Position(1120, 0), {"watcher_name": "controlled_bound_window_click_watcher", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("click_target", "input.click_target", "受控单次左键点击", Position(1480, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1800, 0), {"message": "V4.29.1 controlled bound-window click_target finished"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全拒绝", Position(1480, 180), {"message": "V4.29.1 controlled click safely rejected; no real input"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_bound", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_monitor_success", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_safe", "exec", "watch_template", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_watch_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_monitor_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_safe", "exec", "monitor_poll", "no_event", "log_safe", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_click_safe", "exec", "click_target", "failure", "log_safe", "exec_in"),
        ],
    )


def make_bound_window_watcher_template_headless_action_target_safety_demo_project() -> BlueprintV2Project:
    """V4.28.3 demo: bound-window watcher template safety/provider gate matrix.

    Both watcher failure and monitor no-event paths deliberately pass through
    target.from_watcher_event so stale coordinates cannot be reused silently.
    """
    return BlueprintV2Project(
        name="V4.28.3 Bound-window Watcher Template Safety / Provider Gate Demo",
        entry_node="start",
        settings={
            "description": "Synthetic bound-window watcher.template_match safety/provider gate matrix; every rejected case must produce no ActionTarget and no input.",
            "bound_window_headless_routing": True,
            "real_capture": False,
            "real_input": False,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_bound", "resource.capture_source", "截图源：bound_mss", Position(0, 220), {"source": "bound_mss"}),
            BlueprintV2Node("template_asset", "resource.template_image", "绑定窗口模板资源", Position(0, 400), {"path": "assets/bound_window_watcher_template_headless_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("watch_template", "watcher.template_match", "绑定窗口 Watcher 安全门", Position(360, 0), {"watcher_name": "bound_window_template_watcher", "threshold": 0.85, "coordinate_space": "screen", "stable_hits": 1, "timeout": 0.0, "interval": 0.0}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次消费", Position(760, 0), {"monitor_name": "bound_window_template_monitor", "max_age_ms": 500}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "绑定窗口事件转目标安全门", Position(1120, 0), {"watcher_name": "bound_window_template_watcher", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("click_target", "input.click_target", "只允许成功案例 Dry-run", Position(1480, -100), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：成功", Position(1800, -100), {"message": "bound-window watcher template safety hit success"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全拒绝", Position(1480, 160), {"message": "bound-window watcher template safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1800, 160), {"message": "UNSAFE: bound-window safety case produced input"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_bound", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_monitor_success", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_monitor_failure", "exec", "watch_template", "failure", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_monitor_target_event", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_target_no_event", "exec", "monitor_poll", "no_event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "failure", "log_unsafe", "exec_in"),
        ],
    )

def make_watcher_template_headless_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.25.4 demo: watcher.template_match miss/stale/scope safety path.

    The graph deliberately routes watcher failure / monitor no_event into
    target.from_watcher_event so the target bridge itself proves it will not
    reuse old coordinates or execute input when no consumable watcher event
    exists.
    """
    return BlueprintV2Project(
        name="V4.25.4 Watcher TemplateMatch Headless Routing Miss/Stale/Scope Safety Demo",
        entry_node="start",
        settings={"description": "Watcher template_match headless safety: hit routes to dry-run input; miss/stale/scope rejected events route through target.from_watcher_event and must not create ActionTarget/input."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("template_asset", "resource.template_image", "Watcher 模板资源", Position(0, 400), {"path": "assets/watcher_template_headless_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("watch_template", "watcher.template_match", "Headless Watcher 模板观察", Position(360, 0), {"watcher_name": "headless_template_watcher", "threshold": 0.85, "coordinate_space": "screen", "stable_hits": 1, "timeout": 0.0, "interval": 0.0}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次消费", Position(760, 0), {"monitor_name": "headless_template_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 事件转目标安全门", Position(1120, 0), {"watcher_name": "headless_template_watcher", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应在安全反例中执行", Position(1480, -100), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：成功", Position(1800, -100), {"message": "watcher template headless action target dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全拒绝", Position(1480, 160), {"message": "watcher template headless route safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1800, 160), {"message": "UNSAFE: watcher template safety case generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_screen", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_monitor_success", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_monitor_failure", "exec", "watch_template", "failure", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_monitor_target_event", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_target_no_event", "exec", "monitor_poll", "no_event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "failure", "log_unsafe", "exec_in"),
        ],
    )


def make_watcher_vision_headless_audit_demo_project() -> BlueprintV2Project:
    """V4.25.1 audit demo: watcher/monitor vision nodes for headless preflight only.

    This project intentionally does not enable watcher vision headless routing.
    It exposes template, multi-template, color and multi-color watcher families,
    plus monitor consumers and a watcher-event target bridge, so the preflight
    CLI can report readiness/blockers before any runtime migration.
    """
    return BlueprintV2Project(
        name="V4.25.1 Watcher Monitor Vision Headless Preflight Audit Demo",
        entry_node="start",
        settings={"description": "Audit-only watcher/monitor vision headless preflight. No real input, no watcher runtime migration."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("template_a", "resource.template_image", "模板 A", Position(0, 400), {"path": "assets/watcher_template_a.png"}),
            BlueprintV2Node("template_b", "resource.template_image", "模板 B", Position(0, 560), {"path": "assets/watcher_template_b.png"}),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集", Position(0, 720), {"space": "screen", "points": _headless_multi_color_points(False)}),
            BlueprintV2Node("watch_template", "watcher.template_match", "Watcher 模板观察", Position(360, 0), {"watcher_name": "audit_template_watcher", "threshold": 0.85, "mock_hit": True, "mock_score": 0.91, "mock_x": 370, "mock_y": 213, "mock_width": 80, "mock_height": 40, "coordinate_space": "screen"}),
            BlueprintV2Node("watch_multi_template", "watcher.multi_template_match", "Watcher 多模板观察", Position(360, 190), {"watcher_name": "audit_multi_template_watcher", "selection_mode": "priority_then_score", "threshold": 0.85, "coordinate_space": "screen"}),
            BlueprintV2Node("watch_color", "watcher.color_match", "Watcher 颜色观察", Position(360, 380), {"watcher_name": "audit_color_watcher", "threshold": 0.85, "mock_hit": True, "mock_score": 0.92, "mock_x": 370, "mock_y": 213, "color": "#F0AA5A", "tolerance": 4, "coordinate_space": "screen"}),
            BlueprintV2Node("watch_multi_color", "watcher.multi_color_match", "Watcher 多点颜色观察", Position(360, 570), {"watcher_name": "audit_multi_color_watcher", "threshold": 0.99, "mock_hit": True, "mock_score": 1.0, "match_mode": "all", "coordinate_space": "screen"}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(820, 0), {"monitor_name": "audit_poll"}),
            BlueprintV2Node("monitor_wait", "monitor.wait_event", "Monitor 等待事件", Position(820, 250), {"monitor_name": "audit_wait", "timeout_ms": 0, "interval_ms": 0}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 事件转目标", Position(1220, 0), {"watcher_name": "audit_template_watcher", "coordinate_space": "source"}),
            BlueprintV2Node("log_done", "core.log", "日志：审计完成", Position(1600, 0), {"message": "watcher vision headless audit demo done"}),
            BlueprintV2Node("log_no_event", "core.log", "日志：无事件", Position(1220, 220), {"message": "watcher vision headless audit demo no event"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch_template", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_a", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch_template", "resource", "cap_screen", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_template_multi", "exec", "watch_template", "success", "watch_multi_template", "exec_in"),
            BlueprintV2Edge("e_watch_template_fail_audit", "exec", "watch_template", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_template_a_multi", "resource", "template_a", "template", "watch_multi_template", "templates"),
            BlueprintV2Edge("e_template_b_multi", "resource", "template_b", "template", "watch_multi_template", "templates"),
            BlueprintV2Edge("e_capture_watch_multi_template", "resource", "cap_screen", "capture_source", "watch_multi_template", "capture_source"),
            BlueprintV2Edge("e_watch_multi_template_color", "exec", "watch_multi_template", "success", "watch_color", "exec_in"),
            BlueprintV2Edge("e_watch_multi_template_fail_audit", "exec", "watch_multi_template", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_colors_watch_color", "resource", "colors", "color_points", "watch_color", "color_points"),
            BlueprintV2Edge("e_capture_watch_color", "resource", "cap_screen", "capture_source", "watch_color", "capture_source"),
            BlueprintV2Edge("e_watch_color_multi_color", "exec", "watch_color", "success", "watch_multi_color", "exec_in"),
            BlueprintV2Edge("e_watch_color_fail_audit", "exec", "watch_color", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_colors_watch_multi_color", "resource", "colors", "color_points", "watch_multi_color", "color_points"),
            BlueprintV2Edge("e_capture_watch_multi_color", "resource", "cap_screen", "capture_source", "watch_multi_color", "capture_source"),
            BlueprintV2Edge("e_watch_multi_color_monitor", "exec", "watch_multi_color", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_multi_color_fail_audit", "exec", "watch_multi_color", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_watch_template_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_monitor_event_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_no_event", "exec", "monitor_poll", "no_event", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_done", "exec", "target_from_watcher", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_target_no_event", "exec", "target_from_watcher", "failure", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_watch_multi_color_wait", "data", "watch_multi_color", "result", "monitor_wait", "watcher_result"),
        ],
    )

def make_blank_project() -> BlueprintV2Project:
    """Create an empty editable Blueprint v2 project.

    This is intentionally a blank canvas: no demo nodes and no entry node.
    Validation/compile will report that an entry node is required until the user
    adds one and marks it as entry.
    """
    project = BlueprintV2Project(
        name="未命名蓝图",
        entry_node="",
        settings={
            "description": "Blank Blueprint v2 project. Add nodes from the palette to begin.",
        },
    )
    materialize_project_editing_identity(project)
    return project


def make_minimal_demo_project() -> BlueprintV2Project:
    project = BlueprintV2Project(
        name="V4.9.1 Blueprint v2 Minimal Demo",
        entry_node="start",
        settings={
            "description": "Clean modular Blueprint v2 demo. No legacy schema, no old kind fallback.",
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("log_hello", "core.log", "日志：开始", Position(260, 0), {"message": "Blueprint v2 demo start"}),
            BlueprintV2Node("wait_1", "core.wait", "等待", Position(520, 0), {"seconds": 0.2}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(780, 0), {"message": "Blueprint v2 demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_log", "exec", "start", "success", "log_hello", "exec_in", label="success"),
            BlueprintV2Edge("e_log_wait", "exec", "log_hello", "success", "wait_1", "exec_in", label="success"),
            BlueprintV2Edge("e_wait_done", "exec", "wait_1", "success", "log_done", "exec_in", label="success"),
        ],
    )
    materialize_project_editing_identity(project)
    return project


def make_probe_action_demo_project() -> BlueprintV2Project:
    """Demo for V4.9.1 resource/probe/action RuntimePlan expansion.

    This uses explicit Blueprint v2 resource edges and mock vision params. It is
    intentionally clean: no legacy template field, no old kind fallback.
    """

    return BlueprintV2Project(
        name="V4.9.1 Resource Probe Action Demo",
        entry_node="start",
        settings={"description": "TemplateResource -> TemplateMatch -> MouseClick demo using clean RuntimePlan."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_login", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 320), {"source": "screen"}),
            BlueprintV2Node(
                "probe_button",
                "vision.template_match",
                "判断按钮",
                Position(300, 0),
                {"threshold": 0.85, "mock_hit": True, "mock_score": 0.99, "mock_x": 640, "mock_y": 360},
            ),
            BlueprintV2Node("click_button", "input.mouse_click", "点击按钮", Position(640, 0), {"x": 640, "y": 360, "button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(940, 0), {"message": "probe-action demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(640, 180), {"message": "probe-action demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_probe", "exec", "start", "success", "probe_button", "exec_in"),
            BlueprintV2Edge("e_template_probe", "resource", "template_login", "template", "probe_button", "template"),
            BlueprintV2Edge("e_capture_probe", "resource", "cap_screen", "capture_source", "probe_button", "capture_source"),
            BlueprintV2Edge("e_probe_click", "exec", "probe_button", "success", "click_button", "exec_in"),
            BlueprintV2Edge("e_probe_fail", "exec", "probe_button", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_click_done", "exec", "click_button", "success", "log_done", "exec_in"),
        ],
    )


def make_color_demo_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="V4.9.1 Multi Color Demo",
        entry_node="start",
        settings={"description": "ColorPointSetResource -> MultiColorMatch demo using clean RuntimePlan."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "colors",
                "resource.color_point_set",
                "颜色点集",
                Position(0, 180),
                {"space": "screen", "points": [{"x": 10, "y": 10, "color": "#FFFFFF"}]},
            ),
            BlueprintV2Node(
                "probe_colors",
                "vision.multi_color_match",
                "多点颜色判断",
                Position(320, 0),
                {"mock_hit": True, "mock_score": 1.0, "tolerance": 20, "match_mode": "all"},
            ),
            BlueprintV2Node("log_done", "core.log", "日志：颜色通过", Position(660, 0), {"message": "multi-color demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_probe", "exec", "start", "success", "probe_colors", "exec_in"),
            BlueprintV2Edge("e_colors_probe", "resource", "colors", "color_points", "probe_colors", "color_points"),
            BlueprintV2Edge("e_probe_done", "exec", "probe_colors", "success", "log_done", "exec_in"),
        ],
    )


def make_logic_branch_demo_project() -> BlueprintV2Project:
    """V4.14.0 logic.compare -> logic.branch demo.

    This expresses control flow through explicit exec/data edges. It does not use
    legacy next/on_error hidden pipeline fields.
    """

    return BlueprintV2Project(
        name="V4.14.0 Logic Branch Demo",
        entry_node="start",
        settings={"description": "Compare -> Branch demo using explicit bool data port."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "compare_true",
                "logic.compare",
                "比较：1 == 1",
                Position(260, 0),
                {"left": "1", "operator": "==", "right": "1", "value_type": "number"},
            ),
            BlueprintV2Node("branch", "logic.branch", "布尔分支", Position(560, 0)),
            BlueprintV2Node("log_true", "core.log", "日志：True", Position(860, -80), {"message": "logic branch true path"}),
            BlueprintV2Node("log_false", "core.log", "日志：False", Position(860, 120), {"message": "logic branch false path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_compare", "exec", "start", "success", "compare_true", "exec_in"),
            BlueprintV2Edge("e_compare_branch", "exec", "compare_true", "success", "branch", "exec_in"),
            BlueprintV2Edge("e_compare_bool", "data", "compare_true", "result", "branch", "condition"),
            BlueprintV2Edge("e_branch_true", "exec", "branch", "true", "log_true", "exec_in"),
            BlueprintV2Edge("e_branch_false", "exec", "branch", "false", "log_false", "exec_in"),
        ],
    )


def make_logic_wait_until_demo_project() -> BlueprintV2Project:
    """V4.14.0 wait_until timeout/success demo.

    The first wait succeeds via explicit mock_condition. The second wait times
    out and exits through the explicit timeout exec port.
    """

    return BlueprintV2Project(
        name="V4.14.0 Logic WaitUntil Demo",
        entry_node="start",
        settings={"description": "WaitUntil success and timeout demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "wait_true",
                "logic.wait_until",
                "等待：True",
                Position(260, 0),
                {"mock_condition": True, "timeout_ms": 0, "interval_ms": 0},
            ),
            BlueprintV2Node("log_success", "core.log", "日志：等待成功", Position(560, -80), {"message": "wait_until success path"}),
            BlueprintV2Node(
                "wait_false",
                "logic.wait_until",
                "等待：False 超时",
                Position(560, 120),
                {"mock_condition": False, "timeout_ms": 0, "interval_ms": 0},
            ),
            BlueprintV2Node("log_timeout", "core.log", "日志：等待超时", Position(900, 120), {"message": "wait_until timeout path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_true", "exec", "start", "success", "wait_true", "exec_in"),
            BlueprintV2Edge("e_wait_true_success", "exec", "wait_true", "success", "log_success", "exec_in"),
            BlueprintV2Edge("e_log_success_wait_false", "exec", "log_success", "success", "wait_false", "exec_in"),
            BlueprintV2Edge("e_wait_false_timeout", "exec", "wait_false", "timeout", "log_timeout", "exec_in"),
        ],
    )


def make_logic_selector_demo_project() -> BlueprintV2Project:
    """V4.14.0 selector demo.

    The selector uses fixed explicit candidate ports. case_b is true, so the run
    should visit log_b.
    """

    return BlueprintV2Project(
        name="V4.14.0 Logic Selector Demo",
        entry_node="start",
        settings={"description": "Selector demo with explicit fixed candidate ports."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "selector",
                "logic.selector",
                "多路选择",
                Position(300, 0),
                {"default_a": False, "default_b": True, "default_c": False},
            ),
            BlueprintV2Node("log_a", "core.log", "日志：A", Position(620, -160), {"message": "selector case A"}),
            BlueprintV2Node("log_b", "core.log", "日志：B", Position(620, 0), {"message": "selector case B"}),
            BlueprintV2Node("log_c", "core.log", "日志：C", Position(620, 160), {"message": "selector case C"}),
            BlueprintV2Node("log_fallback", "core.log", "日志：Fallback", Position(620, 320), {"message": "selector fallback"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_selector", "exec", "start", "success", "selector", "exec_in"),
            BlueprintV2Edge("e_selector_a", "exec", "selector", "case_a", "log_a", "exec_in"),
            BlueprintV2Edge("e_selector_b", "exec", "selector", "case_b", "log_b", "exec_in"),
            BlueprintV2Edge("e_selector_c", "exec", "selector", "case_c", "log_c", "exec_in"),
            BlueprintV2Edge("e_selector_fallback", "exec", "selector", "fallback", "log_fallback", "exec_in"),
        ],
    )


def make_variable_demo_project() -> BlueprintV2Project:
    """V4.14.1 variable store demo.

    set count=1 -> add 2 -> get count -> compare count == 3 -> branch true.
    """

    return BlueprintV2Project(
        name="V4.14.1 Variable Demo",
        entry_node="start",
        settings={"description": "Variable set/add/get demo using RuntimeContext.variable_store."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("set_count", "variable.set", "设置 count=1", Position(260, 0), {"name": "count", "value": "1", "value_type": "number"}),
            BlueprintV2Node("add_count", "variable.add", "count += 2", Position(560, 0), {"name": "count", "delta": 2.0, "initial": 0.0}),
            BlueprintV2Node("get_count", "variable.get", "读取 count", Position(860, 0), {"name": "count", "default": "0", "value_type": "number"}),
            BlueprintV2Node("compare_count", "logic.compare", "比较 count == 3", Position(1160, 0), {"operator": "==", "right": "3", "value_type": "number"}),
            BlueprintV2Node("branch", "logic.branch", "布尔分支", Position(1460, 0)),
            BlueprintV2Node("log_true", "core.log", "日志：变量通过", Position(1760, -80), {"message": "variable demo true path"}),
            BlueprintV2Node("log_false", "core.log", "日志：变量失败", Position(1760, 120), {"message": "variable demo false path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_set", "exec", "start", "success", "set_count", "exec_in"),
            BlueprintV2Edge("e_set_add", "exec", "set_count", "success", "add_count", "exec_in"),
            BlueprintV2Edge("e_add_get", "exec", "add_count", "success", "get_count", "exec_in"),
            BlueprintV2Edge("e_get_compare", "exec", "get_count", "success", "compare_count", "exec_in"),
            BlueprintV2Edge("e_get_value_compare", "data", "get_count", "value", "compare_count", "left_value"),
            BlueprintV2Edge("e_compare_branch", "exec", "compare_count", "success", "branch", "exec_in"),
            BlueprintV2Edge("e_compare_bool", "data", "compare_count", "result", "branch", "condition"),
            BlueprintV2Edge("e_branch_true", "exec", "branch", "true", "log_true", "exec_in"),
            BlueprintV2Edge("e_branch_false", "exec", "branch", "false", "log_false", "exec_in"),
        ],
    )


def make_timer_demo_project() -> BlueprintV2Project:
    """V4.14.1 timer store demo.

    start timer -> wait 0s -> read -> check elapsed >= 0 -> true.
    """

    return BlueprintV2Project(
        name="V4.14.1 Timer Demo",
        entry_node="start",
        settings={"description": "Timer start/read/check demo using RuntimeContext.timer_store."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("timer_start", "timer.start", "启动计时器", Position(260, 0), {"name": "main_timer"}),
            BlueprintV2Node("wait_short", "core.wait", "短等待", Position(560, 0), {"seconds": 0.0}),
            BlueprintV2Node("timer_read", "timer.read", "读取计时器", Position(860, 0), {"name": "main_timer"}),
            BlueprintV2Node("timer_check", "timer.check", "判断耗时>=0", Position(1160, 0), {"name": "main_timer", "operator": ">=", "threshold_ms": 0.0}),
            BlueprintV2Node("log_true", "core.log", "日志：计时通过", Position(1460, -80), {"message": "timer demo true path"}),
            BlueprintV2Node("log_false", "core.log", "日志：计时失败", Position(1460, 120), {"message": "timer demo false path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_timer", "exec", "start", "success", "timer_start", "exec_in"),
            BlueprintV2Edge("e_timer_wait", "exec", "timer_start", "success", "wait_short", "exec_in"),
            BlueprintV2Edge("e_wait_read", "exec", "wait_short", "success", "timer_read", "exec_in"),
            BlueprintV2Edge("e_read_check", "exec", "timer_read", "success", "timer_check", "exec_in"),
            BlueprintV2Edge("e_read_elapsed_check", "data", "timer_read", "elapsed_ms", "timer_check", "elapsed_ms"),
            BlueprintV2Edge("e_check_true", "exec", "timer_check", "true", "log_true", "exec_in"),
            BlueprintV2Edge("e_check_false", "exec", "timer_check", "false", "log_false", "exec_in"),
        ],
    )


def make_expression_demo_project() -> BlueprintV2Project:
    """V4.14.1 expression demo.

    set count=3 and flag=true, then expression routes to true.
    """

    return BlueprintV2Project(
        name="V4.14.1 Expression Demo",
        entry_node="start",
        settings={"description": "Safe expression demo using variable_store values."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("set_count", "variable.set", "设置 count=3", Position(260, 0), {"name": "count", "value": "3", "value_type": "number"}),
            BlueprintV2Node("set_flag", "variable.set", "设置 flag=True", Position(560, 0), {"name": "flag", "value": "true", "value_type": "bool"}),
            BlueprintV2Node("expression", "logic.expression", "表达式判断", Position(860, 0), {"expression": "count >= 3 and flag == True"}),
            BlueprintV2Node("log_true", "core.log", "日志：表达式通过", Position(1160, -80), {"message": "expression demo true path"}),
            BlueprintV2Node("log_false", "core.log", "日志：表达式失败", Position(1160, 120), {"message": "expression demo false path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_count", "exec", "start", "success", "set_count", "exec_in"),
            BlueprintV2Edge("e_count_flag", "exec", "set_count", "success", "set_flag", "exec_in"),
            BlueprintV2Edge("e_flag_expr", "exec", "set_flag", "success", "expression", "exec_in"),
            BlueprintV2Edge("e_expr_true", "exec", "expression", "true", "log_true", "exec_in"),
            BlueprintV2Edge("e_expr_false", "exec", "expression", "false", "log_false", "exec_in"),
        ],
    )


def make_action_target_point_demo_project() -> BlueprintV2Project:
    """V4.14.2 ActionTarget point demo.

    target.point -> input.click_target. The input node consumes an explicit
    ActionTarget v1 instead of carrying mixed x/y target params itself.
    """

    return BlueprintV2Project(
        name="V4.14.2 ActionTarget Point Demo",
        entry_node="start",
        settings={"description": "ActionTarget v1 explicit point -> click_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("target_point", "target.point", "固定点目标", Position(260, 0), {"x": 640, "y": 360, "coordinate_space": "screen", "source_label": "demo_point"}),
            BlueprintV2Node("click_target", "input.click_target", "点击目标", Position(600, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(900, 0), {"message": "action target point demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_target", "exec", "start", "success", "target_point", "exec_in"),
            BlueprintV2Edge("e_target_click", "exec", "target_point", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_point", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_action_target_resource_demo_project() -> BlueprintV2Project:
    """V4.14.2 ActionTarget resource-point demo.

    resource.point -> target.from_resource_point -> input.click_target.
    """

    return BlueprintV2Project(
        name="V4.14.2 ActionTarget Resource Demo",
        entry_node="start",
        settings={"description": "Point resource -> ActionTarget v1 -> click_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point_resource", "resource.point", "点资源", Position(0, 180), {"x": 320, "y": 240, "coordinate_space": "screen", "name": "demo_point_resource"}),
            BlueprintV2Node("target_from_point", "target.from_resource_point", "资源点转目标", Position(300, 0), {"offset_x": 5, "offset_y": -5}),
            BlueprintV2Node("click_target", "input.click_target", "点击资源目标", Position(660, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(980, 0), {"message": "action target resource demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_target", "exec", "start", "success", "target_from_point", "exec_in"),
            BlueprintV2Edge("e_point_target", "resource", "point_resource", "point", "target_from_point", "point"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_point", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_point", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_action_target_move_demo_project() -> BlueprintV2Project:
    """V4.14.2 ActionTarget move demo.

    target.point -> input.move_to_target.
    """

    return BlueprintV2Project(
        name="V4.14.2 ActionTarget Move Demo",
        entry_node="start",
        settings={"description": "ActionTarget v1 explicit point -> move_to_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("target_point", "target.point", "固定点目标", Position(260, 0), {"x": 100, "y": 120, "coordinate_space": "window_client", "source_label": "window_client_demo"}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到目标", Position(600, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(900, 0), {"message": "action target move demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_target", "exec", "start", "success", "target_point", "exec_in"),
            BlueprintV2Edge("e_target_move", "exec", "target_point", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_target_data_move", "data", "target_point", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_complex_input_mouse_demo_project() -> BlueprintV2Project:
    """V4.14.3 complex mouse input demo.

    Two target.point nodes create ActionTarget v1 values. Complex mouse actions
    consume these targets: advanced click, double click, press, scroll, and drag.
    """

    return BlueprintV2Project(
        name="V4.14.3 Complex Input Mouse Demo",
        entry_node="start",
        settings={"description": "Complex ActionTarget-aware mouse input demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("target_a", "target.point", "目标A", Position(260, -80), {"x": 200, "y": 220, "coordinate_space": "screen", "source_label": "mouse_demo_a"}),
            BlueprintV2Node("target_b", "target.point", "目标B", Position(260, 120), {"x": 420, "y": 360, "coordinate_space": "screen", "source_label": "mouse_demo_b"}),
            BlueprintV2Node("click_adv", "input.click_target_adv", "高级点击", Position(600, -120), {"button": "left", "click_count": 1, "interval_ms": 50, "duration_ms": 0}),
            BlueprintV2Node("double_click", "input.double_click_target", "双击", Position(900, -120), {"button": "left", "interval_ms": 80}),
            BlueprintV2Node("press_target", "input.press_target", "长按", Position(1200, -120), {"button": "left", "hold_ms": 250}),
            BlueprintV2Node("scroll_target", "input.scroll_target", "滚轮", Position(1500, -120), {"clicks": -3, "duration_ms": 0}),
            BlueprintV2Node("drag_target", "input.drag_target", "拖拽", Position(1800, -120), {"button": "left", "duration_ms": 300}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(2120, -120), {"message": "complex input mouse demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_a", "exec", "start", "success", "target_a", "exec_in"),
            BlueprintV2Edge("e_a_b", "exec", "target_a", "success", "target_b", "exec_in"),
            BlueprintV2Edge("e_b_click", "exec", "target_b", "success", "click_adv", "exec_in"),
            BlueprintV2Edge("e_click_double", "exec", "click_adv", "success", "double_click", "exec_in"),
            BlueprintV2Edge("e_double_press", "exec", "double_click", "success", "press_target", "exec_in"),
            BlueprintV2Edge("e_press_scroll", "exec", "press_target", "success", "scroll_target", "exec_in"),
            BlueprintV2Edge("e_scroll_drag", "exec", "scroll_target", "success", "drag_target", "exec_in"),
            BlueprintV2Edge("e_drag_done", "exec", "drag_target", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_a_click", "data", "target_a", "target", "click_adv", "target"),
            BlueprintV2Edge("e_a_double", "data", "target_a", "target", "double_click", "target"),
            BlueprintV2Edge("e_a_press", "data", "target_a", "target", "press_target", "target"),
            BlueprintV2Edge("e_a_scroll", "data", "target_a", "target", "scroll_target", "target"),
            BlueprintV2Edge("e_a_drag_from", "data", "target_a", "target", "drag_target", "from_target"),
            BlueprintV2Edge("e_b_drag_to", "data", "target_b", "target", "drag_target", "to_target"),
        ],
    )


def make_complex_input_keyboard_demo_project() -> BlueprintV2Project:
    """V4.14.3 complex keyboard input demo.

    hotkey -> key_sequence -> type_text. These nodes are dry-run by default and
    remain service-agnostic in the minimal RuntimePlan runner.
    """

    return BlueprintV2Project(
        name="V4.14.3 Complex Input Keyboard Demo",
        entry_node="start",
        settings={"description": "Complex keyboard input demo: hotkey / sequence / type_text."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("hotkey", "input.hotkey", "热键", Position(260, 0), {"keys": "ctrl+s"}),
            BlueprintV2Node("key_sequence", "input.key_sequence", "按键序列", Position(560, 0), {"sequence": "w,a,s,d", "interval_ms": 30}),
            BlueprintV2Node("type_text", "input.type_text", "输入文本", Position(860, 0), {"text": "hello automation", "interval_ms": 0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1160, 0), {"message": "complex input keyboard demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_hotkey", "exec", "start", "success", "hotkey", "exec_in"),
            BlueprintV2Edge("e_hotkey_seq", "exec", "hotkey", "success", "key_sequence", "exec_in"),
            BlueprintV2Edge("e_seq_type", "exec", "key_sequence", "success", "type_text", "exec_in"),
            BlueprintV2Edge("e_type_done", "exec", "type_text", "success", "log_done", "exec_in"),
        ],
    )

def make_recognition_target_template_demo_project() -> BlueprintV2Project:
    """V4.14.4 RecognitionResult -> ActionTarget template demo.

    TemplateMatch mock hit -> target.from_recognition -> input.click_target.
    """

    return BlueprintV2Project(
        name="V4.14.4 Recognition Target Template Demo",
        entry_node="start",
        settings={"description": "TemplateMatch RecognitionResult -> ActionTarget -> click_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_login", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("probe_button", "vision.template_match", "识别按钮", Position(300, 0), {"threshold": 0.85, "mock_hit": True, "mock_score": 0.98, "mock_x": 640, "mock_y": 360, "mock_width": 120, "mock_height": 40}),
            BlueprintV2Node("target_from_recognition", "target.from_recognition", "识别转目标", Position(640, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击识别目标", Position(1000, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1300, 0), {"message": "recognition target template demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(640, 180), {"message": "recognition target template demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_probe", "exec", "start", "success", "probe_button", "exec_in"),
            BlueprintV2Edge("e_template_probe", "resource", "template_login", "template", "probe_button", "template"),
            BlueprintV2Edge("e_probe_target", "exec", "probe_button", "success", "target_from_recognition", "exec_in"),
            BlueprintV2Edge("e_probe_fail", "exec", "probe_button", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_probe_result_target", "data", "probe_button", "result", "target_from_recognition", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_recognition", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_recognition", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_recognition", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_recognition_target_offset_demo_project() -> BlueprintV2Project:
    """V4.14.4 RecognitionResult anchor + offset demo.

    Uses a mock detection box and selects the bottom_right anchor with offset.
    """

    return BlueprintV2Project(
        name="V4.14.4 Recognition Target Offset Demo",
        entry_node="start",
        settings={"description": "RecognitionResult box anchor + offset -> move_to_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_box", "resource.template_image", "模板：目标框", Position(0, 180), {"path": "assets/template_box.png"}),
            BlueprintV2Node("probe_box", "vision.template_match", "识别目标框", Position(300, 0), {"threshold": 0.85, "mock_hit": True, "mock_score": 0.95, "mock_x": 500, "mock_y": 300, "mock_width": 100, "mock_height": 80}),
            BlueprintV2Node("target_from_recognition", "target.from_recognition", "右下角+偏移", Position(640, 0), {"anchor": "bottom_right", "offset_x": 10, "offset_y": -5, "coordinate_space": "screen", "require_match": True}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到偏移目标", Position(1000, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1300, 0), {"message": "recognition target offset demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_probe", "exec", "start", "success", "probe_box", "exec_in"),
            BlueprintV2Edge("e_template_probe", "resource", "template_box", "template", "probe_box", "template"),
            BlueprintV2Edge("e_probe_target", "exec", "probe_box", "success", "target_from_recognition", "exec_in"),
            BlueprintV2Edge("e_probe_result_target", "data", "probe_box", "result", "target_from_recognition", "recognition"),
            BlueprintV2Edge("e_target_move", "exec", "target_from_recognition", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_target_data_move", "data", "target_from_recognition", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_recognition_target_fallback_demo_project() -> BlueprintV2Project:
    """V4.14.4 RecognitionResult miss fallback demo.

    A miss still emits a RecognitionResult on the probe failure path. The target
    adapter is configured to use an explicit fallback ActionTarget.
    """

    return BlueprintV2Project(
        name="V4.14.4 Recognition Target Fallback Demo",
        entry_node="start",
        settings={"description": "RecognitionResult miss -> fallback ActionTarget -> click_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_miss", "resource.template_image", "模板：未命中", Position(0, 180), {"path": "assets/template_missing.png"}),
            BlueprintV2Node("probe_missing", "vision.template_match", "识别失败", Position(300, 0), {"threshold": 0.85, "mock_hit": False, "mock_score": 0.10, "mock_x": 0, "mock_y": 0}),
            BlueprintV2Node("target_fallback", "target.from_recognition", "未命中转备用目标", Position(640, 120), {"anchor": "center", "require_match": False, "allow_fallback": True, "fallback_x": 50, "fallback_y": 60, "fallback_coordinate_space": "screen"}),
            BlueprintV2Node("click_target", "input.click_target", "点击备用目标", Position(1000, 120), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：备用完成", Position(1300, 120), {"message": "recognition target fallback demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_probe", "exec", "start", "success", "probe_missing", "exec_in"),
            BlueprintV2Edge("e_template_probe", "resource", "template_miss", "template", "probe_missing", "template"),
            BlueprintV2Edge("e_probe_failure_target", "exec", "probe_missing", "failure", "target_fallback", "exec_in"),
            BlueprintV2Edge("e_probe_result_target", "data", "probe_missing", "result", "target_fallback", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_fallback", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_fallback", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_template_match_binding_demo_project() -> BlueprintV2Project:
    """V4.14.5 TemplateMatch v2 result-binding demo.

    Template resource -> vision.template_match produces RecognitionResult v1,
    explicit score/center outputs, then target.from_recognition converts the
    recognition result into ActionTarget v1 consumed by input.click_target.
    """

    return BlueprintV2Project(
        name="V4.14.5 TemplateMatch v2 Binding Demo",
        entry_node="start",
        settings={"description": "TemplateMatch v2 RecognitionResult/score/center binding -> ActionTarget -> click demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_button", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 320), {"source": "screen"}),
            BlueprintV2Node(
                "template_match",
                "vision.template_match",
                "TemplateMatch v2",
                Position(300, 0),
                {"threshold": 0.85, "mock_hit": True, "mock_score": 0.97, "mock_x": 640, "mock_y": 360, "mock_width": 120, "mock_height": 40, "coordinate_space": "screen"},
            ),
            BlueprintV2Node("target_from_match", "target.from_recognition", "匹配结果转目标", Position(660, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击匹配目标", Position(1020, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 0), {"message": "template match binding demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(660, 180), {"message": "template match binding demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "template_match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template_button", "template", "template_match", "template"),
            BlueprintV2Edge("e_capture_match", "resource", "capture_screen", "capture_source", "template_match", "capture_source"),
            BlueprintV2Edge("e_match_target", "exec", "template_match", "success", "target_from_match", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "template_match", "result", "target_from_match", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_match", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_match", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_template_match_score_branch_demo_project() -> BlueprintV2Project:
    """V4.14.5 TemplateMatch score binding demo.

    The probe's explicit score data output is connected into logic.compare,
    which proves TemplateMatch v2 can feed logic without hidden last_found state.
    """

    return BlueprintV2Project(
        name="V4.14.5 TemplateMatch Score Branch Demo",
        entry_node="start",
        settings={"description": "TemplateMatch v2 score output -> logic.compare -> branch demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_button", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node(
                "template_match",
                "vision.template_match",
                "TemplateMatch v2",
                Position(300, 0),
                {"threshold": 0.85, "mock_hit": True, "mock_score": 0.96, "mock_x": 500, "mock_y": 280, "mock_width": 100, "mock_height": 60},
            ),
            BlueprintV2Node("compare_score", "logic.compare", "score >= 0.90", Position(660, 0), {"left": "0", "operator": ">=", "right": "0.90", "value_type": "number"}),
            BlueprintV2Node("branch", "logic.branch", "分数分支", Position(960, 0)),
            BlueprintV2Node("log_true", "core.log", "日志：高分", Position(1260, -80), {"message": "template match score branch true"}),
            BlueprintV2Node("log_false", "core.log", "日志：低分", Position(1260, 120), {"message": "template match score branch false"}),
            BlueprintV2Node("log_fail", "core.log", "日志：识别失败", Position(660, 180), {"message": "template match score branch probe failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "template_match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template_button", "template", "template_match", "template"),
            BlueprintV2Edge("e_match_compare", "exec", "template_match", "success", "compare_score", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_score_compare", "data", "template_match", "score", "compare_score", "left_value"),
            BlueprintV2Edge("e_compare_branch", "exec", "compare_score", "success", "branch", "exec_in"),
            BlueprintV2Edge("e_compare_bool", "data", "compare_score", "result", "branch", "condition"),
            BlueprintV2Edge("e_branch_true", "exec", "branch", "true", "log_true", "exec_in"),
            BlueprintV2Edge("e_branch_false", "exec", "branch", "false", "log_false", "exec_in"),
        ],
    )



def make_color_match_binding_demo_project() -> BlueprintV2Project:
    """V4.14.6 ColorMatch v2 result-binding demo.

    ColorMatch produces RecognitionResult v1 and explicit point/score outputs,
    then target.from_recognition converts it into ActionTarget v1 consumed by
    input.click_target.
    """

    return BlueprintV2Project(
        name="V4.14.6 ColorMatch v2 Binding Demo",
        entry_node="start",
        settings={"description": "ColorMatch v2 RecognitionResult/point binding -> ActionTarget -> click demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node(
                "color_match",
                "vision.color_match",
                "ColorMatch v2",
                Position(300, 0),
                {"threshold": 0.80, "mock_hit": True, "mock_score": 0.94, "mock_x": 240, "mock_y": 180, "color": "#B97879", "tolerance": 18, "coordinate_space": "screen"},
            ),
            BlueprintV2Node("target_from_color", "target.from_recognition", "颜色结果转目标", Position(660, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击颜色目标", Position(1020, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 0), {"message": "color match binding demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(660, 180), {"message": "color match binding demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match", "exec_in"),
            BlueprintV2Edge("e_capture_color", "resource", "capture_screen", "capture_source", "color_match", "capture_source"),
            BlueprintV2Edge("e_color_target", "exec", "color_match", "success", "target_from_color", "exec_in"),
            BlueprintV2Edge("e_color_fail", "exec", "color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_color_result_target", "data", "color_match", "result", "target_from_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_multi_color_binding_demo_project() -> BlueprintV2Project:
    """V4.14.6 MultiColorMatch v2 point-set binding demo.

    A color point-set resource feeds MultiColorMatch. The minimal runner derives
    a box/center from the explicit point-set when mock_x/mock_y are left at 0,
    proving point-set results can flow through target.from_recognition.
    """

    return BlueprintV2Project(
        name="V4.14.6 MultiColorMatch v2 Binding Demo",
        entry_node="start",
        settings={"description": "ColorPointSet -> MultiColorMatch v2 -> ActionTarget -> move demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "colors",
                "resource.color_point_set",
                "颜色点集",
                Position(0, 180),
                {"space": "screen", "points": [
                    {"x": 100, "y": 100, "color": "#FFFFFF"},
                    {"x": 120, "y": 140, "color": "#B97879"},
                    {"x": 140, "y": 160, "color": "#111111"},
                ]},
            ),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 360), {"source": "screen"}),
            BlueprintV2Node(
                "multi_color_match",
                "vision.multi_color_match",
                "MultiColorMatch v2",
                Position(330, 0),
                {"threshold": 0.85, "mock_hit": True, "mock_score": 0.99, "tolerance": 20, "match_mode": "all", "coordinate_space": "screen"},
            ),
            BlueprintV2Node("target_from_multi", "target.from_recognition", "多点结果转目标", Position(700, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到多点中心", Position(1060, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 0), {"message": "multi color binding demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "multi color binding demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_multi", "exec", "start", "success", "multi_color_match", "exec_in"),
            BlueprintV2Edge("e_colors_multi", "resource", "colors", "color_points", "multi_color_match", "color_points"),
            BlueprintV2Edge("e_capture_multi", "resource", "capture_screen", "capture_source", "multi_color_match", "capture_source"),
            BlueprintV2Edge("e_multi_target", "exec", "multi_color_match", "success", "target_from_multi", "exec_in"),
            BlueprintV2Edge("e_multi_fail", "exec", "multi_color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_multi_result_target", "data", "multi_color_match", "result", "target_from_multi", "recognition"),
            BlueprintV2Edge("e_target_move", "exec", "target_from_multi", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_move", "data", "target_from_multi", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_color_score_branch_demo_project() -> BlueprintV2Project:
    """V4.14.6 ColorMatch score/matched binding demo.

    The color probe's explicit score output feeds logic.compare and then
    logic.branch without relying on hidden last_found/global state.
    """

    return BlueprintV2Project(
        name="V4.14.6 Color Score Branch Demo",
        entry_node="start",
        settings={"description": "ColorMatch v2 score output -> logic.compare -> branch demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 180), {"source": "screen"}),
            BlueprintV2Node(
                "color_match",
                "vision.color_match",
                "ColorMatch v2",
                Position(300, 0),
                {"threshold": 0.80, "mock_hit": True, "mock_score": 0.93, "mock_x": 320, "mock_y": 240, "color": "#00FFAA", "tolerance": 16},
            ),
            BlueprintV2Node("compare_score", "logic.compare", "score >= 0.90", Position(660, 0), {"left": "0", "operator": ">=", "right": "0.90", "value_type": "number"}),
            BlueprintV2Node("branch", "logic.branch", "分数分支", Position(960, 0)),
            BlueprintV2Node("log_true", "core.log", "日志：高分", Position(1260, -80), {"message": "color score branch true"}),
            BlueprintV2Node("log_false", "core.log", "日志：低分", Position(1260, 120), {"message": "color score branch false"}),
            BlueprintV2Node("log_fail", "core.log", "日志：识别失败", Position(660, 180), {"message": "color score branch probe failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match", "exec_in"),
            BlueprintV2Edge("e_capture_color", "resource", "capture_screen", "capture_source", "color_match", "capture_source"),
            BlueprintV2Edge("e_color_compare", "exec", "color_match", "success", "compare_score", "exec_in"),
            BlueprintV2Edge("e_color_fail", "exec", "color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_score_compare", "data", "color_match", "score", "compare_score", "left_value"),
            BlueprintV2Edge("e_compare_branch", "exec", "compare_score", "success", "branch", "exec_in"),
            BlueprintV2Edge("e_compare_bool", "data", "compare_score", "result", "branch", "condition"),
            BlueprintV2Edge("e_branch_true", "exec", "branch", "true", "log_true", "exec_in"),
            BlueprintV2Edge("e_branch_false", "exec", "branch", "false", "log_false", "exec_in"),
        ],
    )


def make_coordinate_target_offset_demo_project() -> BlueprintV2Project:
    """V4.14.7 CoordinateSpace v1 target.offset demo."""

    return BlueprintV2Project(
        name="V4.14.7 Coordinate Target Offset Demo",
        entry_node="start",
        settings={"description": "ActionTarget(window_client) -> target.offset -> move_to_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("target_point", "target.point", "窗口客户区点", Position(260, 0), {"x": 100, "y": 200, "coordinate_space": "window_client", "source_label": "window_client_point"}),
            BlueprintV2Node("target_offset", "target.offset", "目标偏移", Position(560, 0), {"offset_x": 10, "offset_y": -5}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到偏移目标", Position(860, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1160, 0), {"message": "coordinate target offset demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_target", "exec", "start", "success", "target_point", "exec_in"),
            BlueprintV2Edge("e_target_offset", "exec", "target_point", "success", "target_offset", "exec_in"),
            BlueprintV2Edge("e_target_data_offset", "data", "target_point", "target", "target_offset", "target"),
            BlueprintV2Edge("e_offset_move", "exec", "target_offset", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_offset_data_move", "data", "target_offset", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_capture_region_recognition_target_demo_project() -> BlueprintV2Project:
    """V4.14.7 region/capture CoordinateSpace v1 demo.

    RecognitionResult is produced in region coordinates, then converted to
    screen coordinates using the explicit source_region resource offset.
    """

    return BlueprintV2Project(
        name="V4.14.7 Capture Region Recognition Target Demo",
        entry_node="start",
        settings={"description": "region-space recognition -> target.from_recognition -> target.convert_space -> click demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("region_ui", "resource.region", "识别区域", Position(0, 180), {"x": 100, "y": 200, "width": 300, "height": 160, "space": "screen"}),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 360), {"source": "screen"}),
            BlueprintV2Node(
                "color_match_region",
                "vision.color_match",
                "区域内颜色判断",
                Position(330, 0),
                {"threshold": 0.80, "mock_hit": True, "mock_score": 0.95, "mock_x": 20, "mock_y": 30, "color": "#33AAFF", "tolerance": 16, "coordinate_space": "region"},
            ),
            BlueprintV2Node("target_from_region", "target.from_recognition", "区域识别转目标", Position(700, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("convert_to_screen", "target.convert_space", "转换到屏幕坐标", Position(1040, 0), {"to_space": "screen"}),
            BlueprintV2Node("click_target", "input.click_target", "点击屏幕目标", Position(1380, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1680, 0), {"message": "capture region recognition target demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "capture region recognition target demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match_region", "exec_in"),
            BlueprintV2Edge("e_region_color", "resource", "region_ui", "region", "color_match_region", "region"),
            BlueprintV2Edge("e_capture_color", "resource", "capture_screen", "capture_source", "color_match_region", "capture_source"),
            BlueprintV2Edge("e_color_target", "exec", "color_match_region", "success", "target_from_region", "exec_in"),
            BlueprintV2Edge("e_color_fail", "exec", "color_match_region", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_color_result_target", "data", "color_match_region", "result", "target_from_region", "recognition"),
            BlueprintV2Edge("e_target_convert", "exec", "target_from_region", "success", "convert_to_screen", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_region", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_convert", "data", "target_from_region", "target", "convert_to_screen", "target"),
            BlueprintV2Edge("e_convert_click", "exec", "convert_to_screen", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_convert_data_click", "data", "convert_to_screen", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_target_space_convert_demo_project() -> BlueprintV2Project:
    """V4.14.7 target.convert_space + target.debug_log demo."""

    return BlueprintV2Project(
        name="V4.14.7 Target Space Convert Demo",
        entry_node="start",
        settings={"description": "ActionTarget(capture) -> target.convert_space -> target.debug_log -> move demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("capture_target", "target.point", "截图内点", Position(260, 0), {"x": 50, "y": 60, "coordinate_space": "capture", "source_label": "capture_point"}),
            BlueprintV2Node("convert_to_screen", "target.convert_space", "转换到屏幕", Position(560, 0), {"to_space": "screen"}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(880, 0)),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到转换目标", Position(1180, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1480, 0), {"message": "target space convert demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_target", "exec", "start", "success", "capture_target", "exec_in"),
            BlueprintV2Edge("e_target_convert", "exec", "capture_target", "success", "convert_to_screen", "exec_in"),
            BlueprintV2Edge("e_target_data_convert", "data", "capture_target", "target", "convert_to_screen", "target"),
            BlueprintV2Edge("e_convert_debug", "exec", "convert_to_screen", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_convert_data_debug", "data", "convert_to_screen", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_move", "exec", "debug_target", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_debug_data_move", "data", "debug_target", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_debug_artifact_template_demo_project() -> BlueprintV2Project:
    """V4.14.8 Recognition Debug Artifact template demo.

    Produces RecognitionResult -> ActionTarget -> InputResult so cmd_run writes
    recognition_results.json / action_targets.json / runtime_node_results.json.
    """

    return BlueprintV2Project(
        name="V4.14.8 Debug Artifact Template Demo",
        entry_node="start",
        settings={"description": "TemplateMatch -> target.from_recognition -> debug artifact JSON demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_button", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 340), {"source": "screen"}),
            BlueprintV2Node(
                "template_match",
                "vision.template_match",
                "TemplateMatch 调试产物",
                Position(320, 0),
                {"threshold": 0.85, "mock_hit": True, "mock_score": 0.98, "mock_x": 420, "mock_y": 260, "mock_width": 120, "mock_height": 60, "coordinate_space": "screen"},
            ),
            BlueprintV2Node("target_from_match", "target.from_recognition", "识别转目标", Position(700, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击目标", Position(1040, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1340, 0), {"message": "debug artifact template demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "debug artifact template demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "template_match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template_button", "template", "template_match", "template"),
            BlueprintV2Edge("e_capture_match", "resource", "capture_screen", "capture_source", "template_match", "capture_source"),
            BlueprintV2Edge("e_match_target", "exec", "template_match", "success", "target_from_match", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "template_match", "result", "target_from_match", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_match", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_match", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_debug_artifact_color_demo_project() -> BlueprintV2Project:
    """V4.14.8 Recognition Debug Artifact color demo."""

    return BlueprintV2Project(
        name="V4.14.8 Debug Artifact Color Demo",
        entry_node="start",
        settings={"description": "ColorMatch -> target.from_recognition -> debug artifact JSON demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node(
                "color_match",
                "vision.color_match",
                "ColorMatch 调试产物",
                Position(320, 0),
                {"threshold": 0.80, "mock_hit": True, "mock_score": 0.93, "mock_x": 300, "mock_y": 180, "color": "#33AAFF", "tolerance": 16, "coordinate_space": "screen"},
            ),
            BlueprintV2Node("target_from_color", "target.from_recognition", "颜色识别转目标", Position(700, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到目标", Position(1040, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1340, 0), {"message": "debug artifact color demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "debug artifact color demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match", "exec_in"),
            BlueprintV2Edge("e_capture_color", "resource", "capture_screen", "capture_source", "color_match", "capture_source"),
            BlueprintV2Edge("e_color_target", "exec", "color_match", "success", "target_from_color", "exec_in"),
            BlueprintV2Edge("e_color_fail", "exec", "color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_color_result_target", "data", "color_match", "result", "target_from_color", "recognition"),
            BlueprintV2Edge("e_target_move", "exec", "target_from_color", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_move", "data", "target_from_color", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_debug_artifact_coordinate_target_demo_project() -> BlueprintV2Project:
    """V4.14.8 Recognition Debug Artifact coordinate-transform demo.

    This demo intentionally runs last in debug coverage. It produces all four
    latest artifact files with non-empty recognition/action-target/transform
    data, making debug-artifacts --check deterministic.
    """

    return BlueprintV2Project(
        name="V4.14.8 Debug Artifact Coordinate Target Demo",
        entry_node="start",
        settings={"description": "Region-space recognition -> target conversion -> coordinate transform -> debug artifact JSON demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("region_ui", "resource.region", "识别区域", Position(0, 180), {"x": 80, "y": 120, "width": 240, "height": 180, "space": "screen"}),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 360), {"source": "screen"}),
            BlueprintV2Node(
                "color_match_region",
                "vision.color_match",
                "区域内颜色识别",
                Position(340, 0),
                {"threshold": 0.80, "mock_hit": True, "mock_score": 0.96, "mock_x": 40, "mock_y": 50, "color": "#B97879", "tolerance": 18, "coordinate_space": "region"},
            ),
            BlueprintV2Node("target_from_region", "target.from_recognition", "区域识别转目标", Position(720, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("convert_to_screen", "target.convert_space", "转换到屏幕", Position(1080, 0), {"to_space": "screen"}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1400, 0)),
            BlueprintV2Node("click_target", "input.click_target", "点击转换目标", Position(1720, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(2040, 0), {"message": "debug artifact coordinate target demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(720, 180), {"message": "debug artifact coordinate target demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match_region", "exec_in"),
            BlueprintV2Edge("e_region_color", "resource", "region_ui", "region", "color_match_region", "region"),
            BlueprintV2Edge("e_capture_color", "resource", "capture_screen", "capture_source", "color_match_region", "capture_source"),
            BlueprintV2Edge("e_color_target", "exec", "color_match_region", "success", "target_from_region", "exec_in"),
            BlueprintV2Edge("e_color_fail", "exec", "color_match_region", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_color_result_target", "data", "color_match_region", "result", "target_from_region", "recognition"),
            BlueprintV2Edge("e_target_convert", "exec", "target_from_region", "success", "convert_to_screen", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_region", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_convert", "data", "target_from_region", "target", "convert_to_screen", "target"),
            BlueprintV2Edge("e_convert_debug", "exec", "convert_to_screen", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_convert_data_debug", "data", "convert_to_screen", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_click", "exec", "debug_target", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_debug_data_click", "data", "debug_target", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_run_report_template_success_demo_project() -> BlueprintV2Project:
    """V4.14.9 Run Report template success demo."""

    project = make_debug_artifact_template_demo_project()
    project.name = "V4.14.9 Run Report Template Success Demo"
    project.settings["description"] = "TemplateMatch success path used to write run_summary/failure_report/debug_timeline."
    for node in project.nodes:
        if node.id == "log_done":
            node.params["message"] = "run report template success demo done"
        if node.id == "log_fail":
            node.params["message"] = "run report template success demo failed"
    return project


def make_run_report_color_success_demo_project() -> BlueprintV2Project:
    """V4.14.9 Run Report color success demo."""

    project = make_debug_artifact_color_demo_project()
    project.name = "V4.14.9 Run Report Color Success Demo"
    project.settings["description"] = "ColorMatch success path used to write run_summary/failure_report/debug_timeline."
    for node in project.nodes:
        if node.id == "log_done":
            node.params["message"] = "run report color success demo done"
        if node.id == "log_fail":
            node.params["message"] = "run report color success demo failed"
    return project


def make_run_report_recognition_miss_demo_project() -> BlueprintV2Project:
    """V4.14.9 Run Report recognition-miss demo.

    This is a controlled logical miss, not a process failure. The miss follows a
    failure edge to a log node, so CLI regression remains green while the report
    contains attention_events and a human-readable suggestion path.
    """

    return BlueprintV2Project(
        name="V4.14.9 Run Report Recognition Miss Demo",
        entry_node="start",
        settings={"description": "Controlled TemplateMatch miss -> failure edge -> run report attention event demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_button", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 340), {"source": "screen"}),
            BlueprintV2Node(
                "template_match_miss",
                "vision.template_match",
                "TemplateMatch 未命中",
                Position(320, 0),
                {"threshold": 0.85, "mock_hit": False, "mock_score": 0.32, "mock_x": 420, "mock_y": 260, "mock_width": 120, "mock_height": 60, "coordinate_space": "screen"},
            ),
            BlueprintV2Node("log_miss", "core.log", "日志：识别未命中", Position(700, 0), {"message": "run report recognition miss path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "template_match_miss", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template_button", "template", "template_match_miss", "template"),
            BlueprintV2Edge("e_capture_match", "resource", "capture_screen", "capture_source", "template_match_miss", "capture_source"),
            BlueprintV2Edge("e_match_miss", "exec", "template_match_miss", "failure", "log_miss", "exec_in"),
        ],
    )


def make_debug_preview_template_demo_project() -> BlueprintV2Project:
    """V4.14.10 Debug Preview template demo."""

    project = make_debug_artifact_template_demo_project()
    project.name = "V4.14.10 Debug Preview Template Demo"
    project.settings["description"] = "TemplateMatch success path used to write debug preview manifest / annotated metadata."
    for node in project.nodes:
        if node.id == "log_done":
            node.params["message"] = "debug preview template demo done"
        if node.id == "log_fail":
            node.params["message"] = "debug preview template demo failed"
    return project


def make_debug_preview_color_demo_project() -> BlueprintV2Project:
    """V4.14.10 Debug Preview color demo."""

    project = make_debug_artifact_color_demo_project()
    project.name = "V4.14.10 Debug Preview Color Demo"
    project.settings["description"] = "ColorMatch success path used to write debug preview manifest / annotated metadata."
    for node in project.nodes:
        if node.id == "log_done":
            node.params["message"] = "debug preview color demo done"
        if node.id == "log_fail":
            node.params["message"] = "debug preview color demo failed"
    return project


def make_debug_preview_coordinate_target_demo_project() -> BlueprintV2Project:
    """V4.14.10 Debug Preview coordinate-target demo."""

    project = make_debug_artifact_coordinate_target_demo_project()
    project.name = "V4.14.10 Debug Preview Coordinate Target Demo"
    project.settings["description"] = "Region-space recognition -> target conversion -> coordinate transform preview metadata demo."
    for node in project.nodes:
        if node.id == "log_done":
            node.params["message"] = "debug preview coordinate target demo done"
        if node.id == "log_fail":
            node.params["message"] = "debug preview coordinate target demo failed"
    return project


def make_watcher_template_hit_demo_project() -> BlueprintV2Project:
    """V4.15.0 Watcher Template hit demo.

    Minimal Watcher v2 path: watcher.template_match -> monitor.poll_once ->
    target.from_recognition -> input.click_target.  This proves watcher output
    can reuse RecognitionResult / ActionTarget / reports without DetectionBus.
    """

    return BlueprintV2Project(
        name="V4.15.0 Watcher Template Hit Demo",
        entry_node="start",
        settings={"description": "Watcher template hit -> Monitor poll_once -> ActionTarget click demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_button", "resource.template_image", "模板：按钮", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 340), {"source": "screen"}),
            BlueprintV2Node("watch_template", "watcher.template_match", "Watcher 模板命中", Position(330, 0), {"watcher_name": "login_button_watcher", "threshold": 0.85, "mock_hit": True, "mock_score": 0.97, "mock_x": 540, "mock_y": 320, "mock_width": 120, "mock_height": 60, "coordinate_space": "screen"}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(700, 0), {"monitor_name": "login_button_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_recognition", "Watcher 结果转目标", Position(1040, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击 Watcher 目标", Position(1400, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1720, 0), {"message": "watcher template hit demo done"}),
            BlueprintV2Node("log_no_event", "core.log", "日志：无事件", Position(1040, 180), {"message": "watcher template no event"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 220), {"message": "watcher template hit demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("e_template_watch", "resource", "template_button", "template", "watch_template", "template"),
            BlueprintV2Edge("e_capture_watch", "resource", "capture_screen", "capture_source", "watch_template", "capture_source"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_template", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_no_event", "exec", "monitor_poll", "no_event", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_color_hit_demo_project() -> BlueprintV2Project:
    """V4.15.0 Watcher Color hit demo."""

    return BlueprintV2Project(
        name="V4.15.0 Watcher Color Hit Demo",
        entry_node="start",
        settings={"description": "Watcher color hit -> Monitor wait_event -> ActionTarget move demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("capture_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("watch_color", "watcher.color_match", "Watcher 颜色命中", Position(320, 0), {"watcher_name": "hp_color_watcher", "threshold": 0.80, "mock_hit": True, "mock_score": 0.94, "mock_x": 300, "mock_y": 180, "color": "#33AAFF", "tolerance": 16, "coordinate_space": "screen"}),
            BlueprintV2Node("monitor_wait", "monitor.wait_event", "Monitor 等待事件", Position(680, 0), {"monitor_name": "hp_color_monitor", "timeout_ms": 0, "interval_ms": 0}),
            BlueprintV2Node("target_from_color", "target.from_recognition", "颜色事件转目标", Position(1040, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到目标", Position(1380, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1700, 0), {"message": "watcher color hit demo done"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：超时", Position(1040, 180), {"message": "watcher color timeout"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(680, 200), {"message": "watcher color hit demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_color", "exec_in"),
            BlueprintV2Edge("e_capture_watch", "resource", "capture_screen", "capture_source", "watch_color", "capture_source"),
            BlueprintV2Edge("e_watch_wait", "exec", "watch_color", "success", "monitor_wait", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_wait", "data", "watch_color", "result", "monitor_wait", "watcher_result"),
            BlueprintV2Edge("e_wait_target", "exec", "monitor_wait", "event", "target_from_color", "exec_in"),
            BlueprintV2Edge("e_wait_timeout", "exec", "monitor_wait", "timeout", "log_timeout", "exec_in"),
            BlueprintV2Edge("e_wait_result_target", "data", "monitor_wait", "result", "target_from_color", "recognition"),
            BlueprintV2Edge("e_target_move", "exec", "target_from_color", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_move", "data", "target_from_color", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_monitor_wait_event_demo_project() -> BlueprintV2Project:
    """V4.15.0 Monitor wait_event timeout demo.

    The Watcher deliberately misses. The miss is routed into monitor.wait_event,
    which takes the timeout path while still writing watcher/monitor artifacts.
    """

    return BlueprintV2Project(
        name="V4.15.0 Monitor Wait Event Demo",
        entry_node="start",
        settings={"description": "Watcher miss -> monitor.wait_event timeout report/preview demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_color_miss", "watcher.color_match", "Watcher 颜色未命中", Position(320, 0), {"watcher_name": "missing_color_watcher", "threshold": 0.80, "mock_hit": False, "mock_score": 0.22, "mock_x": 80, "mock_y": 90, "color": "#FF0000", "tolerance": 10, "coordinate_space": "screen"}),
            BlueprintV2Node("monitor_wait", "monitor.wait_event", "Monitor 等待超时", Position(700, 0), {"monitor_name": "missing_color_monitor", "timeout_ms": 0, "interval_ms": 0}),
            BlueprintV2Node("log_event", "core.log", "日志：事件", Position(1040, -100), {"message": "monitor wait event unexpectedly hit"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：超时", Position(1040, 120), {"message": "monitor wait event timeout path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_color_miss", "exec_in"),
            BlueprintV2Edge("e_watch_miss_wait", "exec", "watch_color_miss", "failure", "monitor_wait", "exec_in"),
            BlueprintV2Edge("e_watch_result_wait", "data", "watch_color_miss", "result", "monitor_wait", "watcher_result"),
            BlueprintV2Edge("e_wait_event", "exec", "monitor_wait", "event", "log_event", "exec_in"),
            BlueprintV2Edge("e_wait_timeout", "exec", "monitor_wait", "timeout", "log_timeout", "exec_in"),
        ],
    )


def make_watcher_target_click_demo_project() -> BlueprintV2Project:
    """V4.15.0 Watcher -> ActionTarget click demo with region conversion."""

    return BlueprintV2Project(
        name="V4.15.0 Watcher Target Click Demo",
        entry_node="start",
        settings={"description": "Region-space watcher -> target.from_recognition -> target.convert_space -> click."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("region_ui", "resource.region", "Watcher 区域", Position(0, 180), {"x": 100, "y": 200, "width": 300, "height": 160, "space": "screen"}),
            BlueprintV2Node("watch_color_region", "watcher.color_match", "区域 Watcher", Position(340, 0), {"watcher_name": "region_color_watcher", "threshold": 0.80, "mock_hit": True, "mock_score": 0.96, "mock_x": 25, "mock_y": 35, "color": "#B97879", "tolerance": 18, "coordinate_space": "region"}),
            BlueprintV2Node("target_from_region", "target.from_recognition", "Watcher 识别转目标", Position(720, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("convert_to_screen", "target.convert_space", "转换到屏幕", Position(1080, 0), {"to_space": "screen"}),
            BlueprintV2Node("click_target", "input.click_target", "点击 Watcher 目标", Position(1400, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1720, 0), {"message": "watcher target click demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(720, 180), {"message": "watcher target click demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_color_region", "exec_in"),
            BlueprintV2Edge("e_region_watch", "resource", "region_ui", "region", "watch_color_region", "region"),
            BlueprintV2Edge("e_watch_target", "exec", "watch_color_region", "success", "target_from_region", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_color_region", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_target", "data", "watch_color_region", "result", "target_from_region", "recognition"),
            BlueprintV2Edge("e_target_convert", "exec", "target_from_region", "success", "convert_to_screen", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_region", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_convert", "data", "target_from_region", "target", "convert_to_screen", "target"),
            BlueprintV2Edge("e_convert_click", "exec", "convert_to_screen", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_convert_data_click", "data", "convert_to_screen", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_report_preview_demo_project() -> BlueprintV2Project:
    """V4.15.0 Watcher report/preview demo using multi-color watcher."""

    return BlueprintV2Project(
        name="V4.15.0 Watcher Report Preview Demo",
        entry_node="start",
        settings={"description": "Multi-color watcher -> monitor consumption provenance -> target.from_watcher_event -> debug/input path used to verify report/preview surfaces."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集", Position(0, 180), {"space": "screen", "points": [{"x": 100, "y": 120, "color": "#FFFFFF"}, {"x": 140, "y": 120, "color": "#FFFFFF"}, {"x": 120, "y": 160, "color": "#FFFFFF"}]}),
            BlueprintV2Node("watch_multi", "watcher.multi_color_match", "多点 Watcher", Position(340, 0), {"watcher_name": "multi_color_report_watcher", "mock_hit": True, "mock_score": 0.99, "tolerance": 20, "match_mode": "all", "coordinate_space": "screen"}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(700, 0), {"monitor_name": "multi_color_report_monitor"}),
            BlueprintV2Node("target_from_multi", "target.from_watcher_event", "Monitor 事件转目标", Position(1040, 0), {"watcher_name": "multi_color_report_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("convert_target", "target.convert_space", "目标空间转换", Position(1360, 0), {"to_space": "window_client"}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1680, 0)),
            BlueprintV2Node("move_target", "input.move_to_target", "移动目标", Position(2000, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(2320, 0), {"message": "watcher report preview demo done"}),
            BlueprintV2Node("log_no_event", "core.log", "日志：无事件", Position(1040, 180), {"message": "watcher report preview no event"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi", "exec_in"),
            BlueprintV2Edge("e_colors_watch", "resource", "colors", "color_points", "watch_multi", "color_points"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_multi", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_multi", "exec_in"),
            BlueprintV2Edge("e_poll_no_event", "exec", "monitor_poll", "no_event", "log_no_event", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_multi", "watcher_result"),
            BlueprintV2Edge("e_target_convert", "exec", "target_from_multi", "success", "convert_target", "exec_in"),
            BlueprintV2Edge("e_target_data_convert", "data", "target_from_multi", "target", "convert_target", "target"),
            BlueprintV2Edge("e_convert_debug", "exec", "convert_target", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_convert_data_debug", "data", "convert_target", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_move", "exec", "debug_target", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_debug_data_move", "data", "debug_target", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )



def make_watcher_stable_hits_demo_project() -> BlueprintV2Project:
    """V4.15.2 Watcher stable_hits demo.

    The mocked Watcher reports hit=True on every attempt, but stable_hits=2
    forces the minimal runner to perform two scheduled observations before the
    success edge is taken. This verifies the Watcher v2 lifecycle metadata
    without introducing DetectionBus/background observers.
    """

    return BlueprintV2Project(
        name="V4.15.2 Watcher Stable Hits Demo",
        entry_node="start",
        settings={"description": "Watcher stable_hits=2 requires two consecutive mock hits before Monitor consumes the event."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_stable", "watcher.color_match", "Watcher 稳定命中", Position(330, 0), {"watcher_name": "stable_color_watcher", "mock_hit": True, "mock_score": 0.95, "mock_x": 220, "mock_y": 160, "color": "#B97879", "tolerance": 16, "coordinate_space": "screen", "timeout": 0.05, "interval": 0.01, "stable_hits": 2}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(700, 0), {"monitor_name": "stable_color_monitor"}),
            BlueprintV2Node("log_done", "core.log", "日志：稳定命中", Position(1040, 0), {"message": "watcher stable hits demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "watcher stable hits demo failed"}),
            BlueprintV2Node("log_no_event", "core.log", "日志：无事件", Position(1040, 180), {"message": "watcher stable hits no event"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_stable", "exec_in"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_stable", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_stable", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_stable", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_done", "exec", "monitor_poll", "event", "log_done", "exec_in"),
            BlueprintV2Edge("e_poll_no_event", "exec", "monitor_poll", "no_event", "log_no_event", "exec_in"),
        ],
    )


def make_watcher_timeout_demo_project() -> BlueprintV2Project:
    """V4.15.2 Watcher timeout demo.

    The Watcher repeatedly misses until timeout and then takes the failure edge.
    The generated watcher_events.json keeps attempts/elapsed/timeout metadata
    so the UI report can explain why no event was emitted.
    """

    return BlueprintV2Project(
        name="V4.15.2 Watcher Timeout Demo",
        entry_node="start",
        settings={"description": "Watcher miss path with timeout/interval metadata."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_timeout", "watcher.color_match", "Watcher 超时", Position(330, 0), {"watcher_name": "timeout_color_watcher", "mock_hit": False, "mock_score": 0.18, "mock_x": 80, "mock_y": 90, "color": "#FF0000", "tolerance": 10, "coordinate_space": "screen", "timeout": 0.03, "interval": 0.01, "stable_hits": 1}),
            BlueprintV2Node("monitor_wait", "monitor.wait_event", "Monitor 消费超时结果", Position(700, 0), {"monitor_name": "timeout_color_monitor", "timeout_ms": 0, "interval_ms": 0}),
            BlueprintV2Node("log_unexpected", "core.log", "日志：意外命中", Position(1040, -120), {"message": "watcher timeout unexpectedly hit"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：超时", Position(1040, 100), {"message": "watcher timeout demo timeout path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_timeout", "exec_in"),
            BlueprintV2Edge("e_watch_success", "exec", "watch_timeout", "success", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_watch_monitor", "exec", "watch_timeout", "failure", "monitor_wait", "exec_in"),
            BlueprintV2Edge("e_watch_result_monitor", "data", "watch_timeout", "result", "monitor_wait", "watcher_result"),
            BlueprintV2Edge("e_monitor_event", "exec", "monitor_wait", "event", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_monitor_timeout", "exec", "monitor_wait", "timeout", "log_timeout", "exec_in"),
        ],
    )

def make_watcher_cooldown_demo_project() -> BlueprintV2Project:
    """V4.15.2.1 Watcher cooldown demo.

    Two same-name Watcher nodes run back-to-back. The first one emits an event;
    the second one is suppressed by cooldown, proving repeat-trigger throttling
    without DetectionBus/background observer semantics.
    """

    return BlueprintV2Project(
        name="V4.15.2.1 Watcher Cooldown Demo",
        entry_node="start",
        settings={"description": "Same-name Watcher cooldown suppresses an immediate duplicate trigger."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_first", "watcher.color_match", "Watcher 首次命中", Position(330, 0), {"watcher_name": "cooldown_color_watcher", "mock_hit": True, "mock_score": 0.96, "mock_x": 260, "mock_y": 180, "color": "#B97879", "tolerance": 16, "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1, "cooldown": 1.0, "rearm_on_disappear": False}),
            BlueprintV2Node("watch_duplicate", "watcher.color_match", "Watcher 冷却抑制", Position(700, 0), {"watcher_name": "cooldown_color_watcher", "mock_hit": True, "mock_score": 0.96, "mock_x": 260, "mock_y": 180, "color": "#B97879", "tolerance": 16, "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1, "cooldown": 1.0, "rearm_on_disappear": False}),
            BlueprintV2Node("monitor_suppressed", "monitor.wait_event", "Monitor 消费冷却结果", Position(1040, 80), {"monitor_name": "cooldown_color_monitor", "timeout_ms": 0, "interval_ms": 0}),
            BlueprintV2Node("log_cooldown", "core.log", "日志：冷却成功", Position(1380, 120), {"message": "watcher cooldown demo suppressed duplicate trigger"}),
            BlueprintV2Node("log_unexpected", "core.log", "日志：意外重复", Position(1040, -120), {"message": "watcher cooldown demo duplicate unexpectedly triggered"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_first", "exec_in"),
            BlueprintV2Edge("e_first_second", "exec", "watch_first", "success", "watch_duplicate", "exec_in"),
            BlueprintV2Edge("e_dup_unexpected", "exec", "watch_duplicate", "success", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_dup_monitor", "exec", "watch_duplicate", "failure", "monitor_suppressed", "exec_in"),
            BlueprintV2Edge("e_dup_result_monitor", "data", "watch_duplicate", "result", "monitor_suppressed", "watcher_result"),
            BlueprintV2Edge("e_monitor_event", "exec", "monitor_suppressed", "event", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_monitor_timeout", "exec", "monitor_suppressed", "timeout", "log_cooldown", "exec_in"),
        ],
    )


def make_watcher_rearm_demo_project() -> BlueprintV2Project:
    """V4.15.2.1 Watcher rearm_on_disappear demo.

    Same-name Watcher sequence:
    1) hit -> event emitted and watcher is disarmed,
    2) hit while still visible -> suppressed until disappear,
    3) miss -> watcher is rearmed,
    4) hit again -> event emitted.
    """

    base_params = {"watcher_name": "rearm_color_watcher", "mock_score": 0.94, "mock_x": 280, "mock_y": 190, "color": "#B97879", "tolerance": 16, "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1, "cooldown": 0.0, "rearm_on_disappear": True}
    return BlueprintV2Project(
        name="V4.15.2.1 Watcher Rearm On Disappear Demo",
        entry_node="start",
        settings={"description": "Watcher rearm_on_disappear requires a miss before the same watcher can emit a second event."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_first", "watcher.color_match", "Watcher 首次命中", Position(300, 0), {**base_params, "mock_hit": True}),
            BlueprintV2Node("watch_still_present", "watcher.color_match", "Watcher 等待消失", Position(620, 0), {**base_params, "mock_hit": True}),
            BlueprintV2Node("watch_disappear", "watcher.color_match", "Watcher 观察消失", Position(940, 90), {**base_params, "mock_hit": False, "mock_score": 0.12}),
            BlueprintV2Node("watch_second", "watcher.color_match", "Watcher 再次命中", Position(1260, 90), {**base_params, "mock_hit": True}),
            BlueprintV2Node("log_done", "core.log", "日志：重装完成", Position(1600, 90), {"message": "watcher rearm_on_disappear demo done"}),
            BlueprintV2Node("log_selfcheck", "core.log", "日志：自检快速路径", Position(940, -120), {"message": "watcher rearm demo self-check fast path"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_first", "exec_in"),
            BlueprintV2Edge("e_first_present", "exec", "watch_first", "success", "watch_still_present", "exec_in"),
            BlueprintV2Edge("e_present_selfcheck", "exec", "watch_still_present", "success", "log_selfcheck", "exec_in"),
            BlueprintV2Edge("e_present_disappear", "exec", "watch_still_present", "failure", "watch_disappear", "exec_in"),
            BlueprintV2Edge("e_disappear_second", "exec", "watch_disappear", "failure", "watch_second", "exec_in"),
            BlueprintV2Edge("e_second_done", "exec", "watch_second", "success", "log_done", "exec_in"),
        ],
    )



def make_watcher_target_click_advanced_demo_project() -> BlueprintV2Project:
    """V4.15.3 Watcher -> ActionTarget advanced click demo.

    A connected Monitor result is converted by target.from_watcher_event with
    watcher-name validation and explicit offset metadata. This remains a local
    data binding demo; it does not introduce DetectionBus.
    """

    return BlueprintV2Project(
        name="V4.15.3 Watcher Target Click Advanced Demo",
        entry_node="start",
        settings={"description": "Watcher/Monitor result -> target.from_watcher_event -> click with offset and consumed_watcher metadata."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_button", "watcher.template_match", "Watcher 模板命中", Position(320, 0), {"watcher_name": "advanced_button_watcher", "threshold": 0.85, "mock_hit": True, "mock_score": 0.98, "mock_x": 540, "mock_y": 320, "mock_width": 120, "mock_height": 60, "coordinate_space": "screen"}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(680, 0), {"monitor_name": "advanced_button_monitor"}),
            BlueprintV2Node("target_from_event", "target.from_watcher_event", "Watcher 事件转目标", Position(1040, 0), {"watcher_name": "advanced_button_watcher", "anchor": "center", "offset_x": 10, "offset_y": -5, "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击 Watcher 目标", Position(1400, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1720, 0), {"message": "watcher target click advanced demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1040, 180), {"message": "watcher target click advanced demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_button", "exec_in"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_button", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_button", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_button", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_event", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_event", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_event", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_event", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_target_offset_demo_project() -> BlueprintV2Project:
    """V4.15.3 Watcher target offset trace demo."""

    return BlueprintV2Project(
        name="V4.15.3 Watcher Target Offset Demo",
        entry_node="start",
        settings={"description": "Watcher color hit -> target.from_watcher_event offset trace -> target.debug_log."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_color", "watcher.color_match", "Watcher 颜色命中", Position(320, 0), {"watcher_name": "offset_color_watcher", "mock_hit": True, "mock_score": 0.95, "mock_x": 200, "mock_y": 100, "color": "#B97879", "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_event", "target.from_watcher_event", "Watcher 偏移目标", Position(680, 0), {"watcher_name": "offset_color_watcher", "offset_x": 12, "offset_y": 18, "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1040, 0)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 0), {"message": "watcher target offset demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(680, 180), {"message": "watcher target offset demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_color", "exec_in"),
            BlueprintV2Edge("e_watch_target", "exec", "watch_color", "success", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_target", "data", "watch_color", "result", "target_from_event", "watcher_result"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_event", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_event", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_event", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_target_random_demo_project() -> BlueprintV2Project:
    """V4.15.3 Watcher box_random + random_radius demo."""

    return BlueprintV2Project(
        name="V4.15.3 Watcher Target Random Demo",
        entry_node="start",
        settings={"description": "Watcher template box -> random point in box + radius perturbation -> dry-run move."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_box", "watcher.template_match", "Watcher 框命中", Position(320, 0), {"watcher_name": "random_box_watcher", "mock_hit": True, "mock_score": 0.97, "mock_x": 400, "mock_y": 300, "mock_width": 40, "mock_height": 20, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_event", "target.from_watcher_event", "Watcher 随机目标", Position(680, 0), {"watcher_name": "random_box_watcher", "box_random": True, "random_radius": 3, "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("move_target", "input.move_to_target", "移动到随机目标", Position(1040, 0), {"duration": 0.0}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 0), {"message": "watcher target random demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(680, 180), {"message": "watcher target random demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_box", "exec_in"),
            BlueprintV2Edge("e_watch_target", "exec", "watch_box", "success", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_box", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_target", "data", "watch_box", "result", "target_from_event", "watcher_result"),
            BlueprintV2Edge("e_target_move", "exec", "target_from_event", "success", "move_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_event", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_move", "data", "target_from_event", "target", "move_target", "target"),
            BlueprintV2Edge("e_move_done", "exec", "move_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_target_fallback_demo_project() -> BlueprintV2Project:
    """V4.15.3 Watcher event fallback demo.

    The watcher misses, but target.from_watcher_event is configured to keep the
    connected RecognitionResult as a fallback target for recovery/debug paths.
    """

    return BlueprintV2Project(
        name="V4.15.3 Watcher Target Fallback Demo",
        entry_node="start",
        settings={"description": "Watcher miss -> target.from_watcher_event fallback_to_recognition_result -> debug log."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_miss", "watcher.color_match", "Watcher 未命中", Position(320, 0), {"watcher_name": "fallback_color_watcher", "mock_hit": False, "mock_score": 0.20, "mock_x": 160, "mock_y": 90, "color": "#FF0000", "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_event", "target.from_watcher_event", "Watcher 备用目标", Position(680, 0), {"watcher_name": "fallback_color_watcher", "require_event": True, "fallback_to_recognition_result": True, "offset_x": 5, "offset_y": 5, "coordinate_space": "source"}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1040, 0)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 0), {"message": "watcher target fallback demo done"}),
            BlueprintV2Node("log_unexpected", "core.log", "日志：意外命中", Position(680, -160), {"message": "watcher target fallback unexpectedly hit"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_miss", "exec_in"),
            BlueprintV2Edge("e_watch_unexpected", "exec", "watch_miss", "success", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_watch_target", "exec", "watch_miss", "failure", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_watch_result_target", "data", "watch_miss", "result", "target_from_event", "watcher_result"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_event", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_unexpected_fail", "exec", "target_from_event", "failure", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_event", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def _multi_template_candidates_for_demo() -> list[dict]:
    return [
        {"name": "low_score_button", "path": "assets/button_low.png", "enabled": True, "priority": 10, "threshold": 0.80, "mock_hit": True, "mock_score": 0.86, "mock_x": 320, "mock_y": 180, "mock_width": 80, "mock_height": 40},
        {"name": "high_score_button", "path": "assets/button_high.png", "enabled": True, "priority": 20, "threshold": 0.80, "mock_hit": True, "mock_score": 0.96, "mock_x": 420, "mock_y": 240, "mock_width": 100, "mock_height": 50},
        {"name": "disabled_button", "path": "assets/button_disabled.png", "enabled": False, "priority": 99, "threshold": 0.80, "mock_hit": True, "mock_score": 0.99, "mock_x": 999, "mock_y": 999, "mock_width": 100, "mock_height": 50},
    ]


def make_multi_template_match_best_score_demo_project() -> BlueprintV2Project:
    """V4.15.4 MultiTemplateMatch best_score selection demo."""
    return BlueprintV2Project(
        name="V4.15.4 MultiTemplateMatch Best Score Demo",
        entry_node="start",
        settings={"description": "MultiTemplateMatch v2 selects the highest score candidate."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("match_multi", "vision.multi_template_match", "多模板：最高分", Position(320, 0), {"selection_mode": "best_score", "templates": _multi_template_candidates_for_demo(), "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_recognition", "target.from_recognition", "识别转目标", Position(700, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1040, 0)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 0), {"message": "multi template best score demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "multi template best score demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match_multi", "exec_in"),
            BlueprintV2Edge("e_match_target", "exec", "match_multi", "success", "target_from_recognition", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "match_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "match_multi", "result", "target_from_recognition", "recognition"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_recognition", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_recognition", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_recognition", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def make_multi_template_match_priority_demo_project() -> BlueprintV2Project:
    """V4.15.4 MultiTemplateMatch priority_then_score selection demo."""
    candidates = [
        {"name": "high_score_low_priority", "path": "assets/high_score.png", "enabled": True, "priority": 10, "threshold": 0.80, "mock_hit": True, "mock_score": 0.97, "mock_x": 400, "mock_y": 200, "mock_width": 80, "mock_height": 40},
        {"name": "priority_button", "path": "assets/priority.png", "enabled": True, "priority": 80, "threshold": 0.80, "mock_hit": True, "mock_score": 0.91, "mock_x": 520, "mock_y": 260, "mock_width": 120, "mock_height": 60},
    ]
    return BlueprintV2Project(
        name="V4.15.4 MultiTemplateMatch Priority Demo",
        entry_node="start",
        settings={"description": "MultiTemplateMatch v2 priority_then_score chooses higher priority before score."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("match_multi", "vision.multi_template_match", "多模板：优先级", Position(320, 0), {"selection_mode": "priority_then_score", "templates": candidates, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_recognition", "target.from_recognition", "识别转目标", Position(700, 0), {"anchor": "center", "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1040, 0)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 0), {"message": "multi template priority demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "multi template priority demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match_multi", "exec_in"),
            BlueprintV2Edge("e_match_target", "exec", "match_multi", "success", "target_from_recognition", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "match_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "match_multi", "result", "target_from_recognition", "recognition"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_recognition", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_recognition", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_recognition", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def make_multi_template_target_click_demo_project() -> BlueprintV2Project:
    """V4.15.4 MultiTemplateMatch -> ActionTarget -> click demo."""
    return BlueprintV2Project(
        name="V4.15.4 MultiTemplate Target Click Demo",
        entry_node="start",
        settings={"description": "MultiTemplateMatch v2 result can drive target.from_recognition and click_target."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("match_multi", "vision.multi_template_match", "多模板命中", Position(320, 0), {"selection_mode": "best_score", "templates": _multi_template_candidates_for_demo(), "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_recognition", "target.from_recognition", "识别转点击目标", Position(700, 0), {"anchor": "center", "offset_x": 10, "offset_y": -5, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "点击多模板目标", Position(1060, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1400, 0), {"message": "multi template target click demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(700, 180), {"message": "multi template target click demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match_multi", "exec_in"),
            BlueprintV2Edge("e_match_target", "exec", "match_multi", "success", "target_from_recognition", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "match_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "match_multi", "result", "target_from_recognition", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_recognition", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_recognition", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_recognition", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_multi_template_miss_fallback_demo_project() -> BlueprintV2Project:
    """V4.15.4 MultiTemplateMatch miss -> fixed fallback target demo."""
    candidates = [
        {"name": "missing_a", "path": "assets/missing_a.png", "enabled": True, "priority": 10, "threshold": 0.90, "mock_hit": False, "mock_score": 0.30, "mock_x": 100, "mock_y": 100, "mock_width": 80, "mock_height": 40},
        {"name": "missing_b", "path": "assets/missing_b.png", "enabled": True, "priority": 20, "threshold": 0.90, "mock_hit": True, "mock_score": 0.40, "mock_x": 160, "mock_y": 120, "mock_width": 80, "mock_height": 40},
    ]
    return BlueprintV2Project(
        name="V4.15.4 MultiTemplate Miss Fallback Demo",
        entry_node="start",
        settings={"description": "MultiTemplate miss path still carries candidate summary and can generate a fixed fallback ActionTarget."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("match_multi", "vision.multi_template_match", "多模板未命中", Position(320, 0), {"selection_mode": "priority_then_score", "templates": candidates, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_recognition", "target.from_recognition", "备用目标", Position(700, 120), {"anchor": "center", "coordinate_space": "source", "require_match": True, "allow_fallback": True, "fallback_x": 88, "fallback_y": 66, "fallback_coordinate_space": "screen"}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1040, 120)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1360, 120), {"message": "multi template miss fallback demo done"}),
            BlueprintV2Node("log_unexpected", "core.log", "日志：意外命中", Position(700, -120), {"message": "multi template miss fallback unexpectedly hit"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match_multi", "exec_in"),
            BlueprintV2Edge("e_match_unexpected", "exec", "match_multi", "success", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_match_fallback", "exec", "match_multi", "failure", "target_from_recognition", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "match_multi", "result", "target_from_recognition", "recognition"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_recognition", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_unexpected_fail", "exec", "target_from_recognition", "failure", "log_unexpected", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_recognition", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_multi_template_demo_project() -> BlueprintV2Project:
    """V4.15.4 Watcher MultiTemplateMatch local lifecycle demo."""
    candidates = [
        {"name": "watch_low", "path": "assets/watch_low.png", "enabled": True, "priority": 20, "threshold": 0.80, "mock_hit": True, "mock_score": 0.88, "mock_x": 300, "mock_y": 180, "mock_width": 80, "mock_height": 40},
        {"name": "watch_priority", "path": "assets/watch_priority.png", "enabled": True, "priority": 60, "threshold": 0.80, "mock_hit": True, "mock_score": 0.90, "mock_x": 620, "mock_y": 360, "mock_width": 120, "mock_height": 60},
    ]
    return BlueprintV2Project(
        name="V4.15.4 Watcher MultiTemplate Demo",
        entry_node="start",
        settings={"description": "Watcher multi-template result can be consumed by Monitor and target.from_watcher_event without DetectionBus."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_multi", "watcher.multi_template_match", "Watcher 多模板", Position(320, 0), {"watcher_name": "multi_template_watcher", "selection_mode": "priority_then_score", "templates": candidates, "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(700, 0), {"monitor_name": "multi_template_monitor"}),
            BlueprintV2Node("target_from_event", "target.from_watcher_event", "Watcher 多模板转目标", Position(1040, 0), {"watcher_name": "multi_template_watcher", "anchor": "center", "offset_x": 5, "offset_y": 5, "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1400, 0)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1720, 0), {"message": "watcher multi template demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1040, 180), {"message": "watcher multi template demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi", "exec_in"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_multi", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_event", "watcher_result"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_event", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_event", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_event", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_multi_template_resource_input_demo_project() -> BlueprintV2Project:
    """V4.15.6.1 demo: multiple resource.template_image nodes feed one MultiTemplate templates port."""
    return BlueprintV2Project(
        name="V4.15.6.1 Watcher MultiTemplate Resource Input Demo",
        entry_node="start",
        settings={"description": "Multiple template_image resource nodes connect to watcher.multi_template_match.templates (PortSpec.multiple=True)."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("tmpl_low", "resource.template_image", "模板：低优先", Position(0, 180), {"name": "resource_low", "path": "assets/resource_low.png", "priority": 10, "threshold": 0.80, "mock_hit": True, "mock_score": 0.95, "mock_x": 410, "mock_y": 210, "mock_width": 80, "mock_height": 40, "coordinate_space": "screen"}),
            BlueprintV2Node("tmpl_priority", "resource.template_image", "模板：高优先", Position(0, 320), {"name": "resource_priority", "path": "assets/resource_priority.png", "priority": 80, "threshold": 0.80, "mock_hit": True, "mock_score": 0.90, "mock_x": 660, "mock_y": 380, "mock_width": 120, "mock_height": 60, "coordinate_space": "screen"}),
            BlueprintV2Node("watch_multi", "watcher.multi_template_match", "Watcher 多模板资源输入", Position(360, 0), {"watcher_name": "multi_template_resource_watcher", "selection_mode": "priority_then_score", "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(740, 0), {"monitor_name": "multi_template_resource_monitor"}),
            BlueprintV2Node("target_from_event", "target.from_watcher_event", "Watcher 事件转目标", Position(1080, 0), {"watcher_name": "multi_template_resource_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标调试", Position(1420, 0)),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1740, 0), {"message": "watcher multi template resource input demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1080, 180), {"message": "watcher multi template resource input demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi", "exec_in"),
            BlueprintV2Edge("e_template_low_watch", "resource", "tmpl_low", "template", "watch_multi", "templates"),
            BlueprintV2Edge("e_template_priority_watch", "resource", "tmpl_priority", "template", "watch_multi", "templates"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_multi", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_event", "watcher_result"),
            BlueprintV2Edge("e_target_debug", "exec", "target_from_event", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_event", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_debug", "data", "target_from_event", "target", "debug_target", "target"),
            BlueprintV2Edge("e_debug_done", "exec", "debug_target", "success", "log_done", "exec_in"),
        ],
    )


def make_output_backend_bound_window_contract_demo_project() -> BlueprintV2Project:
    """V4.15.8 bound-window output contract demo.

    The CLI runner remains dry-run, but this demo keeps the ActionTarget in
    window_client space so Debug Surface / InputResult can show the exact
    coordinate space that bound_foreground_pyautogui will convert in the Qt UI.
    """
    return BlueprintV2Project(
        name="V4.15.8 Bound Window Output Contract Demo",
        entry_node="start",
        settings={"description": "window_client ActionTarget -> click_target dry-run contract for bound_foreground_pyautogui OutputBackend v1.1."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "窗口客户区目标点", Position(300, 0), {"x": 24, "y": 36, "coordinate_space": "window_client", "source_label": "bound_window_output_contract"}),
            BlueprintV2Node("click", "input.click_target", "点击窗口目标 dry-run", Position(640, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(980, 0), {"message": "bound window output contract demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_click", "exec", "point", "success", "click", "exec_in"),
            BlueprintV2Edge("e_point_click_target", "data", "point", "target", "click", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
        ],
    )


def make_output_backend_dry_run_demo_project() -> BlueprintV2Project:
    """V4.15.7 OutputBackend / InputService v2 dry-run contract demo."""
    return BlueprintV2Project(
        name="V4.15.7 OutputBackend DryRun Demo",
        entry_node="start",
        settings={"description": "ActionTarget -> click_target and hotkey both produce OutputBackend/InputResult v1 dry-run diagnostics."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "输出目标点", Position(300, 0), {"x": 320, "y": 180, "coordinate_space": "screen", "source_label": "output_backend_demo"}),
            BlueprintV2Node("click", "input.click_target", "点击目标 dry-run", Position(640, 0), {"button": "left"}),
            BlueprintV2Node("hotkey", "input.hotkey", "热键 dry-run", Position(980, 0), {"keys": "ctrl+s"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1300, 0), {"message": "output backend dry run demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_click", "exec", "point", "success", "click", "exec_in"),
            BlueprintV2Edge("e_point_click_target", "data", "point", "target", "click", "target"),
            BlueprintV2Edge("e_click_hotkey", "exec", "click", "success", "hotkey", "exec_in"),
            BlueprintV2Edge("e_hotkey_done", "exec", "hotkey", "success", "log_done", "exec_in"),
        ],
    )



def make_strict_port_action_target_demo_project() -> BlueprintV2Project:
    """V4.15.8.1 strict port contract demo.

    One output port carries exactly one data contract: target.convert_space.target
    is data/action_target.  It fans out to both target.debug_log and
    input.mouse_click.target, while exec edges explicitly schedule each node.
    """
    return BlueprintV2Project(
        name="V4.15.8.1 Strict Port ActionTarget Demo",
        entry_node="start",
        settings={
            "description": "target.point -> target.convert_space -> input.mouse_click.target; ActionTarget data fans out to debug and input while exec remains explicit.",
            "port_contract_rule": "one_port_one_data_contract; data_edges_do_not_schedule_execution",
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "窗口客户区点", Position(300, 0), {"x": 24, "y": 36, "coordinate_space": "window_client", "source_label": "strict_port_demo"}),
            BlueprintV2Node("convert_space", "target.convert_space", "转为屏幕坐标", Position(640, 0), {"to_space": "screen"}),
            BlueprintV2Node("debug_target", "target.debug_log", "目标数据整理/调试", Position(980, -120)),
            BlueprintV2Node("mouse_click", "input.mouse_click", "鼠标点击 ActionTarget", Position(980, 80), {"target_mode": "connected_action_target", "button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 80), {"message": "strict port action target demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_convert", "exec", "point", "success", "convert_space", "exec_in"),
            BlueprintV2Edge("e_point_target_convert", "data", "point", "target", "convert_space", "target"),
            BlueprintV2Edge("e_convert_debug", "exec", "convert_space", "success", "debug_target", "exec_in"),
            BlueprintV2Edge("e_debug_click", "exec", "debug_target", "success", "mouse_click", "exec_in"),
            BlueprintV2Edge("e_click_done", "exec", "mouse_click", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_convert_target_debug", "data", "convert_space", "target", "debug_target", "target"),
            BlueprintV2Edge("e_convert_target_click", "data", "convert_space", "target", "mouse_click", "target"),
        ],
    )


def make_auto_data_link_recognition_target_demo_project() -> BlueprintV2Project:
    """V4.15.8.3 demo for exec-connect auto data link pattern.

    It materializes the wires that the editor auto-adds when users connect:
      template_match.success -> target.from_recognition.exec_in
      target.from_recognition.success -> input.mouse_click.exec_in
    """
    return BlueprintV2Project(
        name="V4.15.8.3 Auto Data-Link Recognition Target Demo",
        entry_node="start",
        settings={"description": "TemplateMatch -> TargetFromRecognition -> MouseClick with explicit auto-link-equivalent data wires."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template", "resource.template_image", "模板资源", Position(0, 180), {"path": "assets/button.png", "mock_hit": True, "mock_score": 0.96, "mock_x": 420, "mock_y": 240}),
            BlueprintV2Node("match", "vision.template_match", "找图", Position(300, 0), {"mock_hit": True, "mock_score": 0.96, "mock_x": 420, "mock_y": 240, "coordinate_space": "screen"}),
            BlueprintV2Node("target", "target.from_recognition", "识别转目标", Position(640, 0), {"anchor": "center", "require_match": True}),
            BlueprintV2Node("click", "input.mouse_click", "点击目标", Position(980, 0), {"target_mode": "connected_action_target", "button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 0), {"message": "auto data link recognition target demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template", "template", "match", "template"),
            BlueprintV2Edge("e_match_target", "exec", "match", "success", "target", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "match", "result", "target", "recognition", label="自动数据"),
            BlueprintV2Edge("e_target_click", "exec", "target", "success", "click", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target", "target", "click", "target", label="自动数据"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
        ],
    )


def make_auto_data_link_action_target_click_demo_project() -> BlueprintV2Project:
    """V4.15.8.3 demo for ActionTarget auto data-link after exec connect."""
    return BlueprintV2Project(
        name="V4.15.8.3 Auto Data-Link ActionTarget Click Demo",
        entry_node="start",
        settings={"description": "target.point -> target.convert_space -> input.mouse_click with explicit auto-link-equivalent ActionTarget wires."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "窗口点", Position(300, 0), {"x": 24, "y": 36, "coordinate_space": "window_client", "source_label": "auto_link_action_target"}),
            BlueprintV2Node("convert", "target.convert_space", "转屏幕坐标", Position(640, 0), {"to_space": "screen"}),
            BlueprintV2Node("click", "input.mouse_click", "鼠标点击", Position(980, 0), {"target_mode": "connected_action_target", "button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 0), {"message": "auto data link action target click demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_convert", "exec", "point", "success", "convert", "exec_in"),
            BlueprintV2Edge("e_point_target_convert", "data", "point", "target", "convert", "target", label="自动数据"),
            BlueprintV2Edge("e_convert_click", "exec", "convert", "success", "click", "exec_in"),
            BlueprintV2Edge("e_convert_target_click", "data", "convert", "target", "click", "target", label="自动数据"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
        ],
    )


def make_flow_sequence_data_fanout_demo_project() -> BlueprintV2Project:
    """V4.15.8.3 demo: data fan-out does not schedule; flow.sequence does."""
    return BlueprintV2Project(
        name="V4.15.8.3 Flow Sequence Data Fanout Demo",
        entry_node="start",
        settings={
            "description": "One ActionTarget data output fans out to debug and click, while flow.sequence explicitly schedules both consumers.",
            "port_contract_rule": "data_edges_do_not_schedule_execution; flow_sequence_schedules_then_ports",
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "共享目标点", Position(300, 0), {"x": 320, "y": 180, "coordinate_space": "screen", "source_label": "fanout_demo"}),
            BlueprintV2Node("sequence", "flow.sequence", "执行序列", Position(640, 0)),
            BlueprintV2Node("debug_target", "target.debug_log", "整理/调试目标", Position(980, -120)),
            BlueprintV2Node("click", "input.click_target", "点击共享目标", Position(980, 120), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 120), {"message": "flow sequence data fanout demo done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_sequence", "exec", "point", "success", "sequence", "exec_in"),
            BlueprintV2Edge("e_sequence_debug", "exec", "sequence", "then_1", "debug_target", "exec_in"),
            BlueprintV2Edge("e_sequence_click", "exec", "sequence", "then_2", "click", "exec_in"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_point_debug_target", "data", "point", "target", "debug_target", "target"),
            BlueprintV2Edge("e_point_click_target", "data", "point", "target", "click", "target"),
        ],
    )


def make_condition_group_expression_demo_project() -> BlueprintV2Project:
    """V4.15.9 ConditionGroup v2 expression routing demo."""
    return BlueprintV2Project(
        name="V4.15.9 ConditionGroup Expression Demo",
        entry_node="start",
        settings={"description": "logic.condition_group routes to case_2 by expression; case exec carries no data."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("set_count", "variable.set", "设置 count=3", Position(260, 0), {"name": "count", "value": "3", "value_type": "number"}),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：表达式",
                Position(560, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True, "case_1_name": "too_low", "case_1_type": "expression", "case_1_expression": "count < 3",
                    "case_2_enabled": True, "case_2_name": "ready", "case_2_type": "expression", "case_2_expression": "count >= 3",
                    "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_low", "core.log", "日志：太低", Position(900, -120), {"message": "condition group expression low"}),
            BlueprintV2Node("log_ready", "core.log", "日志：通过", Position(900, 40), {"message": "condition group expression ready"}),
            BlueprintV2Node("log_none", "core.log", "日志：未命中", Position(900, 220), {"message": "condition group expression none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_set", "exec", "start", "success", "set_count", "exec_in"),
            BlueprintV2Edge("e_set_group", "exec", "set_count", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_group_case1", "exec", "condition_group", "case_1", "log_low", "exec_in"),
            BlueprintV2Edge("e_group_case2", "exec", "condition_group", "case_2", "log_ready", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_group_recognition_score_demo_project() -> BlueprintV2Project:
    """V4.15.9 ConditionGroup v2 recognition_result score routing demo."""
    return BlueprintV2Project(
        name="V4.15.9 ConditionGroup Recognition Score Demo",
        entry_node="start",
        settings={"description": "TemplateMatch recognition_result is evaluated by ConditionGroup; data remains on data ports."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template", "resource.template_image", "模板资源", Position(0, 180), {"path": "assets/button.png"}),
            BlueprintV2Node("match", "vision.template_match", "找图", Position(300, 0), {"mock_hit": True, "mock_score": 0.92, "mock_x": 420, "mock_y": 240, "mock_width": 42, "mock_height": 40}),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：识别分数",
                Position(640, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True, "case_1_name": "high_score", "case_1_type": "recognition_result", "case_1_min_score": 0.90,
                    "case_2_enabled": True, "case_2_name": "low_score", "case_2_type": "recognition_result", "case_2_min_score": 0.50,
                    "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_high", "core.log", "日志：高分", Position(980, -100), {"message": "condition group recognition high score"}),
            BlueprintV2Node("log_low", "core.log", "日志：低分", Position(980, 80), {"message": "condition group recognition low score"}),
            BlueprintV2Node("log_none", "core.log", "日志：未命中", Position(980, 260), {"message": "condition group recognition none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template", "template", "match", "template"),
            BlueprintV2Edge("e_match_group", "exec", "match", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_match_result_group", "data", "match", "result", "condition_group", "recognition"),
            BlueprintV2Edge("e_group_high", "exec", "condition_group", "case_1", "log_high", "exec_in"),
            BlueprintV2Edge("e_group_low", "exec", "condition_group", "case_2", "log_low", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_group_template_cases_demo_project() -> BlueprintV2Project:
    """V4.15.9 ConditionGroup v2 inline template cases demo."""
    return BlueprintV2Project(
        name="V4.15.9 ConditionGroup Template Cases Demo",
        entry_node="start",
        settings={"description": "ConditionGroup evaluates inline template cases and routes to the first matched case."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：内联模板",
                Position(300, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True, "case_1_name": "missing_button", "case_1_type": "template_match", "case_1_mock_hit": False, "case_1_mock_score": 0.20,
                    "case_2_enabled": True, "case_2_name": "target_button", "case_2_type": "template_match", "case_2_mock_hit": True, "case_2_mock_score": 0.96, "case_2_mock_x": 620, "case_2_mock_y": 360, "case_2_mock_width": 50, "case_2_mock_height": 30,
                    "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_case1", "core.log", "日志：Case1", Position(640, -120), {"message": "condition group template case1"}),
            BlueprintV2Node("log_case2", "core.log", "日志：Case2", Position(640, 40), {"message": "condition group template case2"}),
            BlueprintV2Node("log_none", "core.log", "日志：未命中", Position(640, 220), {"message": "condition group template none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_group", "exec", "start", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_group_case1", "exec", "condition_group", "case_1", "log_case1", "exec_in"),
            BlueprintV2Edge("e_group_case2", "exec", "condition_group", "case_2", "log_case2", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_group_target_click_demo_project() -> BlueprintV2Project:
    """V4.15.9 ConditionGroup v2 target pass-through + click demo."""
    return BlueprintV2Project(
        name="V4.15.9 ConditionGroup Target Click Demo",
        entry_node="start",
        settings={"description": "ConditionGroup checks an ActionTarget exists, routes case_1, and separately passes ActionTarget data to click_target."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "目标点", Position(300, 0), {"x": 512, "y": 288, "coordinate_space": "screen", "source_label": "condition_group_target"}),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：目标存在",
                Position(640, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True, "case_1_name": "has_target", "case_1_type": "action_target_exists",
                    "case_2_enabled": False, "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("click", "input.click_target", "点击目标", Position(980, 0), {"button": "left"}),
            BlueprintV2Node("log_none", "core.log", "日志：无目标", Position(980, 180), {"message": "condition group target none"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1320, 0), {"message": "condition group target click done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_group", "exec", "point", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_point_target_group", "data", "point", "target", "condition_group", "target"),
            BlueprintV2Edge("e_group_click", "exec", "condition_group", "case_1", "click", "exec_in"),
            BlueprintV2Edge("e_group_target_click", "data", "condition_group", "action_target", "click", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_group_none_matched_demo_project() -> BlueprintV2Project:
    """V4.15.9 ConditionGroup v2 none_matched demo."""
    return BlueprintV2Project(
        name="V4.15.9 ConditionGroup None Matched Demo",
        entry_node="start",
        settings={"description": "All ConditionGroup cases fail and route through none_matched."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：全部失败",
                Position(300, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True, "case_1_name": "false_a", "case_1_type": "bool", "case_1_bool": False,
                    "case_2_enabled": True, "case_2_name": "false_b", "case_2_type": "expression", "case_2_expression": "False",
                    "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_case1", "core.log", "日志：不应到达", Position(640, -120), {"message": "condition group none unexpected case"}),
            BlueprintV2Node("log_none", "core.log", "日志：未命中", Position(640, 80), {"message": "condition group none matched"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_group", "exec", "start", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_group_case1", "exec", "condition_group", "case_1", "log_case1", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_predicate_recognition_group_demo_project() -> BlueprintV2Project:
    """V4.15.9.3 demo: recognition_result -> condition.from_recognition -> ConditionGroup bool input."""
    return BlueprintV2Project(
        name="V4.15.9.3 Condition Predicate Recognition Group Demo",
        entry_node="start",
        settings={
            "description": "TemplateMatch produces recognition_result; condition.from_recognition converts it to bool/condition_result/action_target; ConditionGroup only routes by case bool.",
            "strict_port_rule": "ConditionGroup consumes prepared bool predicates; recognition_result is adapted explicitly.",
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template", "resource.template_image", "模板资源", Position(0, 180), {"path": "assets/button.png"}),
            BlueprintV2Node("match", "vision.template_match", "找图", Position(300, 0), {"mock_hit": True, "mock_score": 0.94, "mock_x": 480, "mock_y": 260, "mock_width": 56, "mock_height": 34, "coordinate_space": "screen"}),
            BlueprintV2Node("predicate", "condition.from_recognition", "识别转条件", Position(640, 0), {"min_score": 0.90, "emit_action_target": True, "coordinate_space": "source"}),
            BlueprintV2Node("condition_group", "logic.condition_group", "条件组：消费 bool", Position(980, 0), {"evaluation_mode": "order", "case_1_enabled": True, "case_1_name": "button_found", "case_1_type": "bool", "case_2_enabled": False, "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False}),
            BlueprintV2Node("click", "input.click_target", "点击识别目标", Position(1320, 0), {"button": "left"}),
            BlueprintV2Node("debug_condition", "condition.debug_log", "条件调试", Position(980, 220), {"prefix": "[PRED]"}),
            BlueprintV2Node("log_none", "core.log", "日志：未命中", Position(1320, 220), {"message": "predicate recognition none"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1660, 0), {"message": "condition predicate recognition click done"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template", "template", "match", "template"),
            BlueprintV2Edge("e_match_predicate", "exec", "match", "success", "predicate", "exec_in"),
            BlueprintV2Edge("e_match_result_predicate", "data", "match", "result", "predicate", "recognition"),
            BlueprintV2Edge("e_predicate_group", "exec", "predicate", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_predicate_bool_group", "data", "predicate", "result", "condition_group", "case_1_bool"),
            BlueprintV2Edge("e_predicate_debug", "exec", "predicate", "success", "debug_condition", "exec_in"),
            BlueprintV2Edge("e_predicate_condition_debug", "data", "predicate", "condition_result", "debug_condition", "condition_result"),
            BlueprintV2Edge("e_group_click", "exec", "condition_group", "case_1", "click", "exec_in"),
            BlueprintV2Edge("e_predicate_target_click", "data", "predicate", "action_target", "click", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_predicate_target_exists_demo_project() -> BlueprintV2Project:
    """V4.15.9.3 demo: action_target -> condition.action_target_exists -> ConditionGroup bool input."""
    return BlueprintV2Project(
        name="V4.15.9.3 Condition Predicate Target Exists Demo",
        entry_node="start",
        settings={"description": "ActionTarget is checked by condition.action_target_exists before ConditionGroup routes execution."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("point", "target.point", "目标点", Position(300, 0), {"x": 300, "y": 180, "coordinate_space": "screen", "source_label": "predicate_target_exists"}),
            BlueprintV2Node("predicate", "condition.action_target_exists", "目标存在判断", Position(640, 0)),
            BlueprintV2Node("condition_group", "logic.condition_group", "条件组：目标存在", Position(980, 0), {"evaluation_mode": "order", "case_1_enabled": True, "case_1_name": "has_target", "case_1_type": "bool", "case_2_enabled": False, "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False}),
            BlueprintV2Node("click", "input.click_target", "点击目标", Position(1320, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1660, 0), {"message": "condition predicate target exists click done"}),
            BlueprintV2Node("log_none", "core.log", "日志：无目标", Position(1320, 180), {"message": "condition predicate target none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_predicate", "exec", "point", "success", "predicate", "exec_in"),
            BlueprintV2Edge("e_point_target_predicate", "data", "point", "target", "predicate", "target"),
            BlueprintV2Edge("e_predicate_group", "exec", "predicate", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_predicate_bool_group", "data", "predicate", "result", "condition_group", "case_1_bool"),
            BlueprintV2Edge("e_group_click", "exec", "condition_group", "case_1", "click", "exec_in"),
            BlueprintV2Edge("e_predicate_target_click", "data", "predicate", "action_target", "click", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click", "success", "log_done", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_predicate_bool_logic_demo_project() -> BlueprintV2Project:
    """V4.15.9.3 demo: two score predicates -> logic.bool_and -> ConditionGroup."""
    return BlueprintV2Project(
        name="V4.15.9.3 Condition Predicate Bool Logic Demo",
        entry_node="start",
        settings={"description": "Two recognition score checks are combined by logic.bool_and, then routed by ConditionGroup."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_a", "resource.template_image", "模板A", Position(0, 180), {"path": "assets/a.png"}),
            BlueprintV2Node("template_b", "resource.template_image", "模板B", Position(0, 360), {"path": "assets/b.png"}),
            BlueprintV2Node("match_a", "vision.template_match", "找图A", Position(300, -80), {"mock_hit": True, "mock_score": 0.95, "mock_x": 100, "mock_y": 100}),
            BlueprintV2Node("check_a", "condition.score_check", "A分数判断", Position(640, -80), {"min_score": 0.90}),
            BlueprintV2Node("match_b", "vision.template_match", "找图B", Position(300, 120), {"mock_hit": True, "mock_score": 0.88, "mock_x": 200, "mock_y": 200}),
            BlueprintV2Node("check_b", "condition.score_check", "B分数判断", Position(640, 120), {"min_score": 0.80}),
            BlueprintV2Node("bool_and", "logic.bool_and", "A且B", Position(980, 20)),
            BlueprintV2Node("condition_group", "logic.condition_group", "条件组：组合条件", Position(1320, 20), {"evaluation_mode": "order", "case_1_enabled": True, "case_1_name": "both_ok", "case_1_type": "bool", "case_2_enabled": False, "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False}),
            BlueprintV2Node("log_ok", "core.log", "日志：组合通过", Position(1660, 20), {"message": "condition predicate bool logic both ok"}),
            BlueprintV2Node("log_none", "core.log", "日志：组合失败", Position(1660, 220), {"message": "condition predicate bool logic none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match_a", "exec", "start", "success", "match_a", "exec_in"),
            BlueprintV2Edge("e_template_a_match", "resource", "template_a", "template", "match_a", "template"),
            BlueprintV2Edge("e_match_a_check", "exec", "match_a", "success", "check_a", "exec_in"),
            BlueprintV2Edge("e_match_a_result_check", "data", "match_a", "result", "check_a", "recognition"),
            BlueprintV2Edge("e_check_a_match_b", "exec", "check_a", "success", "match_b", "exec_in"),
            BlueprintV2Edge("e_template_b_match", "resource", "template_b", "template", "match_b", "template"),
            BlueprintV2Edge("e_match_b_check", "exec", "match_b", "success", "check_b", "exec_in"),
            BlueprintV2Edge("e_match_b_result_check", "data", "match_b", "result", "check_b", "recognition"),
            BlueprintV2Edge("e_check_b_and", "exec", "check_b", "success", "bool_and", "exec_in"),
            BlueprintV2Edge("e_check_a_bool_and", "data", "check_a", "result", "bool_and", "a"),
            BlueprintV2Edge("e_check_b_bool_and", "data", "check_b", "result", "bool_and", "b"),
            BlueprintV2Edge("e_and_group", "exec", "bool_and", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_and_bool_group", "data", "bool_and", "result", "condition_group", "case_1_bool"),
            BlueprintV2Edge("e_group_ok", "exec", "condition_group", "case_1", "log_ok", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_condition_group_active_eval_demo_project() -> BlueprintV2Project:
    """V4.15.9.4 demo: ConditionGroup actively evaluates attached predicate graphs.

    The group is executed directly from start.  Case 1 is wired to a predicate
    graph whose template probe misses; even though the case params still contain
    expression=True, the external bool binding wins and the group must continue
    to Case 2.  Case 2 hits and routes to log_case2.
    """
    return BlueprintV2Project(
        name="V4.15.9.4 Active ConditionGroup Evaluation Demo",
        entry_node="start",
        settings={
            "description": "ConditionGroup actively evaluates attached predicate graphs; case_1 miss continues to case_2 hit.",
            "strict_port_rule": "External case bool bindings never fallback to expression=True when the predicate output is missing or false.",
            "active_condition_group_eval_v1": True,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_1", "resource.template_image", "模板1：不存在", Position(0, -220), {"path": "assets/missing_case_1.png"}),
            BlueprintV2Node("match_1", "vision.template_match", "条件1找图：不命中", Position(300, -220), {"mock_hit": False, "mock_score": 0.10, "mock_x": 100, "mock_y": 100, "threshold": 0.85}),
            BlueprintV2Node("predicate_1", "condition.from_recognition", "条件1：识别转条件", Position(640, -220), {"min_score": 0.85, "emit_action_target": True}),
            BlueprintV2Node("template_2", "resource.template_image", "模板2：命中", Position(0, 180), {"path": "assets/hit_case_2.png"}),
            BlueprintV2Node("match_2", "vision.template_match", "条件2找图：命中", Position(300, 180), {"mock_hit": True, "mock_score": 0.96, "mock_x": 520, "mock_y": 320, "mock_width": 40, "mock_height": 30, "threshold": 0.85}),
            BlueprintV2Node("predicate_2", "condition.from_recognition", "条件2：识别转条件", Position(640, 180), {"min_score": 0.85, "emit_action_target": True}),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：主动评估",
                Position(980, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True,
                    "case_1_name": "missing_first",
                    "case_1_type": "expression",
                    "case_1_expression": "True",
                    "case_1_priority": 99,
                    "case_2_enabled": True,
                    "case_2_name": "hit_second",
                    "case_2_type": "expression",
                    "case_2_expression": "True",
                    "case_2_priority": 98,
                    "case_3_enabled": False,
                    "case_4_enabled": False,
                    "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_case1", "core.log", "日志：错误走到Case1", Position(1320, -160), {"message": "active condition wrong case1"}),
            BlueprintV2Node("log_case2", "core.log", "日志：正确走Case2", Position(1320, 80), {"message": "active condition case2"}),
            BlueprintV2Node("log_none", "core.log", "日志：无命中", Position(1320, 280), {"message": "active condition none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_group", "exec", "start", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_template_1_match", "resource", "template_1", "template", "match_1", "template"),
            BlueprintV2Edge("e_match_1_predicate", "data", "match_1", "result", "predicate_1", "recognition"),
            BlueprintV2Edge("e_predicate_1_group", "data", "predicate_1", "result", "condition_group", "case_1_bool"),
            BlueprintV2Edge("e_template_2_match", "resource", "template_2", "template", "match_2", "template"),
            BlueprintV2Edge("e_match_2_predicate", "data", "match_2", "result", "predicate_2", "recognition"),
            BlueprintV2Edge("e_predicate_2_group", "data", "predicate_2", "result", "condition_group", "case_2_bool"),
            BlueprintV2Edge("e_group_case1", "exec", "condition_group", "case_1", "log_case1", "exec_in"),
            BlueprintV2Edge("e_group_case2", "exec", "condition_group", "case_2", "log_case2", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )


def make_wait_any_active_eval_demo_project() -> BlueprintV2Project:
    """V4.15.10 demo: WaitAny actively polls attached predicate graphs.

    Condition 1 misses; Condition 2 hits.  WaitAny must route through success
    after selecting condition_2, not through timeout, and must not fallback to
    unbound/default True values.
    """
    return BlueprintV2Project(
        name="V4.15.10 WaitAny Active Evaluation Demo",
        entry_node="start",
        settings={
            "description": "WaitAny actively evaluates attached predicate graphs; first miss continues to second hit.",
            "wait_any_v2": True,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_1", "resource.template_image", "模板1：不存在", Position(0, -220), {"path": "assets/wait_any_missing_1.png"}),
            BlueprintV2Node("match_1", "vision.template_match", "等待条件1：不命中", Position(300, -220), {"mock_hit": False, "mock_score": 0.10, "mock_x": 110, "mock_y": 110, "threshold": 0.85}),
            BlueprintV2Node("predicate_1", "condition.from_recognition", "条件1：识别转条件", Position(640, -220), {"min_score": 0.85, "emit_action_target": True}),
            BlueprintV2Node("template_2", "resource.template_image", "模板2：命中", Position(0, 180), {"path": "assets/wait_any_hit_2.png"}),
            BlueprintV2Node("match_2", "vision.template_match", "等待条件2：命中", Position(300, 180), {"mock_hit": True, "mock_score": 0.97, "mock_x": 620, "mock_y": 360, "mock_width": 42, "mock_height": 28, "threshold": 0.85}),
            BlueprintV2Node("predicate_2", "condition.from_recognition", "条件2：识别转条件", Position(640, 180), {"min_score": 0.85, "emit_action_target": True}),
            BlueprintV2Node(
                "wait_any",
                "logic.wait_any",
                "等待任意条件：主动评估",
                Position(980, 0),
                {
                    "evaluation_mode": "order",
                    "timeout_ms": 0,
                    "interval_ms": 0,
                    "condition_1_enabled": True,
                    "condition_1_name": "missing_first",
                    "condition_1_type": "expression",
                    "condition_1_expression": "True",
                    "condition_2_enabled": True,
                    "condition_2_name": "hit_second",
                    "condition_2_type": "expression",
                    "condition_2_expression": "True",
                    "condition_3_enabled": False,
                    "condition_4_enabled": False,
                    "condition_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_success", "core.log", "日志：任意条件成功", Position(1320, -80), {"message": "wait_any success condition2"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：任意条件超时", Position(1320, 160), {"message": "wait_any timeout"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_any", "exec_in"),
            BlueprintV2Edge("e_template_1_match", "resource", "template_1", "template", "match_1", "template"),
            BlueprintV2Edge("e_match_1_predicate", "data", "match_1", "result", "predicate_1", "recognition"),
            BlueprintV2Edge("e_predicate_1_wait", "data", "predicate_1", "result", "wait_any", "condition_1_bool"),
            BlueprintV2Edge("e_template_2_match", "resource", "template_2", "template", "match_2", "template"),
            BlueprintV2Edge("e_match_2_predicate", "data", "match_2", "result", "predicate_2", "recognition"),
            BlueprintV2Edge("e_predicate_2_wait", "data", "predicate_2", "result", "wait_any", "condition_2_bool"),
            BlueprintV2Edge("e_wait_success", "exec", "wait_any", "success", "log_success", "exec_in"),
            BlueprintV2Edge("e_wait_timeout", "exec", "wait_any", "timeout", "log_timeout", "exec_in"),
        ],
    )


def make_wait_any_timeout_demo_project() -> BlueprintV2Project:
    """V4.15.10 demo: WaitAny routes to timeout when all conditions miss."""
    return BlueprintV2Project(
        name="V4.15.10 WaitAny Timeout Demo",
        entry_node="start",
        settings={"description": "All WaitAny external predicates miss and route through timeout.", "wait_any_v2": True},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_1", "resource.template_image", "模板1：不存在", Position(0, -220), {"path": "assets/wait_any_timeout_missing_1.png"}),
            BlueprintV2Node("match_1", "vision.template_match", "等待条件1：不命中", Position(300, -220), {"mock_hit": False, "mock_score": 0.20, "threshold": 0.85}),
            BlueprintV2Node("predicate_1", "condition.from_recognition", "条件1：识别转条件", Position(640, -220), {"min_score": 0.85}),
            BlueprintV2Node("template_2", "resource.template_image", "模板2：不存在", Position(0, 180), {"path": "assets/wait_any_timeout_missing_2.png"}),
            BlueprintV2Node("match_2", "vision.template_match", "等待条件2：不命中", Position(300, 180), {"mock_hit": False, "mock_score": 0.30, "threshold": 0.85}),
            BlueprintV2Node("predicate_2", "condition.from_recognition", "条件2：识别转条件", Position(640, 180), {"min_score": 0.85}),
            BlueprintV2Node(
                "wait_any",
                "logic.wait_any",
                "等待任意条件：全部失败",
                Position(980, 0),
                {
                    "evaluation_mode": "order",
                    "timeout_ms": 0,
                    "interval_ms": 0,
                    "condition_1_enabled": True,
                    "condition_1_name": "missing_first",
                    "condition_1_type": "bool",
                    "condition_2_enabled": True,
                    "condition_2_name": "missing_second",
                    "condition_2_type": "bool",
                    "condition_3_enabled": False,
                    "condition_4_enabled": False,
                    "condition_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_success", "core.log", "日志：不应成功", Position(1320, -80), {"message": "wait_any wrong success"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：超时", Position(1320, 160), {"message": "wait_any timeout all missed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_any", "exec_in"),
            BlueprintV2Edge("e_template_1_match", "resource", "template_1", "template", "match_1", "template"),
            BlueprintV2Edge("e_match_1_predicate", "data", "match_1", "result", "predicate_1", "recognition"),
            BlueprintV2Edge("e_predicate_1_wait", "data", "predicate_1", "result", "wait_any", "condition_1_bool"),
            BlueprintV2Edge("e_template_2_match", "resource", "template_2", "template", "match_2", "template"),
            BlueprintV2Edge("e_match_2_predicate", "data", "match_2", "result", "predicate_2", "recognition"),
            BlueprintV2Edge("e_predicate_2_wait", "data", "predicate_2", "result", "wait_any", "condition_2_bool"),
            BlueprintV2Edge("e_wait_success", "exec", "wait_any", "success", "log_success", "exec_in"),
            BlueprintV2Edge("e_wait_timeout", "exec", "wait_any", "timeout", "log_timeout", "exec_in"),
        ],
    )


def make_state_machine_scope_demo_project() -> BlueprintV2Project:
    """V4.17.0 demo: StateMachine v0.1 + MonitorScope v1 basics.

    The demo intentionally stays synchronous.  It records state transitions and
    shows that recognition events published after entering ``battle`` inherit the
    active ``battle`` scope.
    """
    return BlueprintV2Project(
        name="V4.17.0 StateMachine Scope Demo",
        entry_node="start",
        settings={
            "description": "StateMachine v0.1 sets menu -> battle and EventBus events inherit active scope.",
            "state_machine": {
                "enabled": True,
                "initial_state": "menu",
                "default_scope": "inline",
                "scopes": [
                    {"id": "menu", "states": ["menu"], "source_nodes": ["menu_match"]},
                    {"id": "battle", "states": ["battle"], "source_nodes": ["battle_match"]},
                ],
            },
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("enter_menu", "state.set", "进入 menu", Position(260, 0), {"state_id": "menu", "scope": "menu"}),
            BlueprintV2Node("to_battle", "state.transition", "切到 battle", Position(560, 0), {"from_state": "menu", "to_state": "battle", "scope": "battle"}),
            BlueprintV2Node("assert_battle", "state.assert", "确认 battle", Position(860, 0), {"expected_state": "battle"}),
            BlueprintV2Node("scope_status", "monitor.scope_status", "作用域状态", Position(1160, 0)),
            BlueprintV2Node("battle_match", "vision.template_match", "battle 识别", Position(1460, 0), {"mock_hit": True, "mock_score": 0.95, "mock_x": 500, "mock_y": 300, "threshold": 0.85}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1760, 0), {"message": "state machine scope demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1160, 180), {"message": "state machine scope demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_menu", "exec", "start", "success", "enter_menu", "exec_in"),
            BlueprintV2Edge("e_menu_battle", "exec", "enter_menu", "success", "to_battle", "exec_in"),
            BlueprintV2Edge("e_battle_assert", "exec", "to_battle", "success", "assert_battle", "exec_in"),
            BlueprintV2Edge("e_assert_scope", "exec", "assert_battle", "success", "scope_status", "exec_in"),
            BlueprintV2Edge("e_assert_fail", "exec", "assert_battle", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_scope_match", "exec", "scope_status", "success", "battle_match", "exec_in"),
            BlueprintV2Edge("e_match_log", "exec", "battle_match", "success", "log_done", "exec_in"),
        ],
    )


def make_state_machine_scope_event_bus_demo_project() -> BlueprintV2Project:
    """V4.17.2 demo: active-scope-gated EventBus consumption.

    A menu recognition event is published first.  After transitioning to battle,
    target.from_event_bus with scope_policy=active_scope rejects the stale menu
    scope event, then accepts a later battle-scoped event.
    """
    return BlueprintV2Project(
        name="V4.17.2 StateMachine Scope-gated EventBus Demo",
        entry_node="start",
        settings={
            "description": "StateMachine active_scope gates EventBus target consumption.",
            "state_machine": {
                "enabled": True,
                "initial_state": "menu",
                "default_scope": "inline",
                "scopes": [
                    {"id": "menu", "states": ["menu"], "source_nodes": ["menu_match"]},
                    {"id": "battle", "states": ["battle"], "source_nodes": ["battle_match"]},
                    {"id": "global", "states": [], "source_nodes": []},
                ],
            },
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("enter_menu", "state.set", "进入 menu", Position(260, 0), {"state_id": "menu", "scope": "menu"}),
            BlueprintV2Node("menu_match", "vision.template_match", "menu 识别", Position(560, 0), {"mock_hit": True, "mock_score": 0.91, "mock_x": 100, "mock_y": 120, "threshold": 0.85}),
            BlueprintV2Node("to_battle", "state.transition", "切到 battle", Position(860, 0), {"from_state": "menu", "to_state": "battle", "scope": "battle"}),
            BlueprintV2Node("assert_battle", "state.assert", "确认 battle", Position(1160, 0), {"expected_state": "battle"}),
            BlueprintV2Node("target_should_reject_menu", "target.from_event_bus", "active_scope 应拒绝 menu", Position(1460, 0), {"source_type": "recognition", "scope_policy": "active_scope", "max_age_ms": 1000, "coordinate_space": "source"}),
            BlueprintV2Node("log_reject_ok", "core.log", "日志：拒绝 menu 正常", Position(1760, 140), {"message": "scope gated rejected menu event"}),
            BlueprintV2Node("battle_match", "vision.template_match", "battle 识别", Position(2060, 0), {"mock_hit": True, "mock_score": 0.97, "mock_x": 500, "mock_y": 300, "threshold": 0.85}),
            BlueprintV2Node("target_battle", "target.from_event_bus", "消费 battle 事件", Position(2360, 0), {"source_type": "recognition", "scope_policy": "active_scope", "max_age_ms": 1000, "coordinate_space": "source"}),
            BlueprintV2Node("click_target", "input.click_target", "点击 battle 目标", Position(2660, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(2960, 0), {"message": "scope gated event bus demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(2360, 220), {"message": "scope gated event bus demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_menu", "exec", "start", "success", "enter_menu", "exec_in"),
            BlueprintV2Edge("e_menu_match", "exec", "enter_menu", "success", "menu_match", "exec_in"),
            BlueprintV2Edge("e_menu_to_battle", "exec", "menu_match", "success", "to_battle", "exec_in"),
            BlueprintV2Edge("e_battle_assert", "exec", "to_battle", "success", "assert_battle", "exec_in"),
            BlueprintV2Edge("e_assert_reject", "exec", "assert_battle", "success", "target_should_reject_menu", "exec_in"),
            BlueprintV2Edge("e_reject_failure_log", "exec", "target_should_reject_menu", "failure", "log_reject_ok", "exec_in"),
            BlueprintV2Edge("e_reject_unexpected", "exec", "target_should_reject_menu", "success", "log_fail", "exec_in"),
            BlueprintV2Edge("e_log_battle_match", "exec", "log_reject_ok", "success", "battle_match", "exec_in"),
            BlueprintV2Edge("e_battle_target", "exec", "battle_match", "success", "target_battle", "exec_in"),
            BlueprintV2Edge("e_battle_target_fail", "exec", "target_battle", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_battle_click", "exec", "target_battle", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_battle_target_data", "data", "target_battle", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )



def make_state_machine_scope_watcher_monitor_demo_project() -> BlueprintV2Project:
    """V4.17.3 demo: active-scope-gated Watcher / Monitor v0.1.

    After transitioning to battle, the menu watcher is blocked locally with
    scope_mismatch, while global and battle watchers remain accepted.  The
    connected monitor also records its scope gate before a dry-run click.
    """
    return BlueprintV2Project(
        name="V4.17.3 Scope-gated Watcher Monitor Demo",
        entry_node="start",
        settings={
            "description": "StateMachine active_scope gates local Watcher / Monitor responses without enabling background scheduler or DetectionBus.",
            "state_machine": {
                "enabled": True,
                "initial_state": "menu",
                "default_scope": "inline",
                "scopes": [
                    {"id": "menu", "states": ["menu"], "source_nodes": ["menu_watcher"]},
                    {"id": "battle", "states": ["battle"], "source_nodes": ["battle_watcher", "battle_monitor"]},
                    {"id": "global", "states": [], "source_nodes": ["global_watcher"]},
                ],
            },
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("enter_menu", "state.set", "进入 menu", Position(260, 0), {"state_id": "menu", "scope": "menu"}),
            BlueprintV2Node("to_battle", "state.transition", "切到 battle", Position(560, 0), {"from_state": "menu", "to_state": "battle", "scope": "battle"}),
            BlueprintV2Node("assert_battle", "state.assert", "确认 battle", Position(860, 0), {"expected_state": "battle"}),
            BlueprintV2Node(
                "menu_watcher",
                "watcher.template_match",
                "menu watcher 应被拒绝",
                Position(1160, 0),
                {
                    "watcher_name": "menu_watcher",
                    "mock_hit": True,
                    "mock_score": 0.93,
                    "mock_x": 100,
                    "mock_y": 120,
                    "threshold": 0.85,
                    "coordinate_space": "screen",
                    "scope": "menu",
                    "scope_policy": "active_scope_or_global",
                },
            ),
            BlueprintV2Node("log_menu_scope_rejected", "core.log", "日志：menu 拒绝正常", Position(1460, 150), {"message": "menu watcher rejected by scope_mismatch"}),
            BlueprintV2Node(
                "global_watcher",
                "watcher.color_match",
                "global watcher 通过",
                Position(1760, 0),
                {
                    "watcher_name": "global_watcher",
                    "mock_hit": True,
                    "mock_score": 0.94,
                    "mock_x": 240,
                    "mock_y": 160,
                    "color": "#33AAFF",
                    "tolerance": 16,
                    "coordinate_space": "screen",
                    "scope": "global",
                    "scope_policy": "active_scope_or_global",
                },
            ),
            BlueprintV2Node(
                "battle_watcher",
                "watcher.template_match",
                "battle watcher 通过",
                Position(2060, 0),
                {
                    "watcher_name": "battle_watcher",
                    "mock_hit": True,
                    "mock_score": 0.97,
                    "mock_x": 500,
                    "mock_y": 300,
                    "mock_width": 120,
                    "mock_height": 60,
                    "threshold": 0.85,
                    "coordinate_space": "screen",
                    "scope": "battle",
                    "scope_policy": "active_scope_or_global",
                },
            ),
            BlueprintV2Node(
                "battle_monitor",
                "monitor.wait_event",
                "battle monitor 等待",
                Position(2360, 0),
                {"monitor_name": "battle_monitor", "timeout_ms": 0, "interval_ms": 0, "scope_policy": "active_scope_or_global"},
            ),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 转目标", Position(2660, 0), {"watcher_name": "battle_watcher", "coordinate_space": "source"}),
            BlueprintV2Node("click_target", "input.click_target", "点击 battle 目标", Position(2960, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(3260, 0), {"message": "scope gated watcher monitor demo done"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(2360, 220), {"message": "scope gated watcher monitor demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_menu", "exec", "start", "success", "enter_menu", "exec_in"),
            BlueprintV2Edge("e_menu_battle", "exec", "enter_menu", "success", "to_battle", "exec_in"),
            BlueprintV2Edge("e_battle_assert", "exec", "to_battle", "success", "assert_battle", "exec_in"),
            BlueprintV2Edge("e_assert_menu_watcher", "exec", "assert_battle", "success", "menu_watcher", "exec_in"),
            BlueprintV2Edge("e_menu_rejected", "exec", "menu_watcher", "failure", "log_menu_scope_rejected", "exec_in"),
            BlueprintV2Edge("e_menu_unexpected", "exec", "menu_watcher", "success", "log_fail", "exec_in"),
            BlueprintV2Edge("e_reject_global", "exec", "log_menu_scope_rejected", "success", "global_watcher", "exec_in"),
            BlueprintV2Edge("e_global_battle", "exec", "global_watcher", "success", "battle_watcher", "exec_in"),
            BlueprintV2Edge("e_global_fail", "exec", "global_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_battle_monitor", "exec", "battle_watcher", "success", "battle_monitor", "exec_in"),
            BlueprintV2Edge("e_battle_fail", "exec", "battle_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_battle_result_monitor", "data", "battle_watcher", "result", "battle_monitor", "watcher_result"),
            BlueprintV2Edge("e_monitor_target", "exec", "battle_monitor", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_monitor_timeout", "exec", "battle_monitor", "timeout", "log_fail", "exec_in"),
            BlueprintV2Edge("e_monitor_result_target", "data", "battle_monitor", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )

def make_state_machine_assert_failure_demo_project() -> BlueprintV2Project:
    """V4.17.0 demo: state.assert failure route."""
    return BlueprintV2Project(
        name="V4.17.0 StateMachine Assert Failure Demo",
        entry_node="start",
        settings={"description": "state.assert routes failure when current state differs.", "state_machine": {"initial_state": "menu", "default_scope": "inline"}},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("enter_menu", "state.set", "进入 menu", Position(260, 0), {"state_id": "menu", "scope": "menu"}),
            BlueprintV2Node("assert_battle", "state.assert", "断言 battle", Position(560, 0), {"expected_state": "battle"}),
            BlueprintV2Node("log_success", "core.log", "日志：不应成功", Position(860, -120), {"message": "state assert wrong success"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败路径", Position(860, 120), {"message": "state assert failure routed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_menu", "exec", "start", "success", "enter_menu", "exec_in"),
            BlueprintV2Edge("e_menu_assert", "exec", "enter_menu", "success", "assert_battle", "exec_in"),
            BlueprintV2Edge("e_assert_success", "exec", "assert_battle", "success", "log_success", "exec_in"),
            BlueprintV2Edge("e_assert_failure", "exec", "assert_battle", "failure", "log_fail", "exec_in"),
        ],
    )


def make_headless_template_action_target_dry_run_demo_project() -> BlueprintV2Project:
    """V4.20.8 demo: project-level headless TemplateMatch -> ActionTarget dry-run."""
    return BlueprintV2Project(
        name="V4.20.8 Headless Template ActionTarget Project Dry-run Demo",
        entry_node="start",
        settings={"description": "Plain Blueprint v2 demo for gated headless template_match -> target.from_recognition -> input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_asset", "resource.template_image", "模板资源", Position(0, 180), {"path": "assets/headless_template_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 320), {"source": "screen"}),
            BlueprintV2Node("template_match", "vision.template_match", "Headless 找图", Position(320, 0), {"threshold": 0.85, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_match", "target.from_recognition", "识别转目标", Position(680, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1040, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1340, 0), {"message": "headless template action target project dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(680, 180), {"message": "headless template action target project dry-run failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "template_match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template_asset", "template", "template_match", "template"),
            BlueprintV2Edge("e_capture_match", "resource", "cap_screen", "capture_source", "template_match", "capture_source"),
            BlueprintV2Edge("e_match_target", "exec", "template_match", "success", "target_from_match", "exec_in"),
            BlueprintV2Edge("e_match_fail", "exec", "template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "template_match", "result", "target_from_match", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_match", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_match", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_template_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.20.9 demo: miss path must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.20.9 Headless Template ActionTarget Miss Safety Demo",
        entry_node="start",
        settings={"description": "Headless template_match miss is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_asset", "resource.template_image", "未命中模板资源", Position(0, 180), {"path": "assets/headless_template_action_target_miss_template.png", "threshold": 0.99}),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 320), {"source": "screen"}),
            BlueprintV2Node("template_match", "vision.template_match", "Headless 找图 Miss", Position(320, 0), {"threshold": 0.99, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_match", "target.from_recognition", "Miss 转目标安全门", Position(680, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1040, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1040, 120), {"message": "headless template action target miss safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1340, -120), {"message": "UNSAFE: miss generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_match", "exec", "start", "success", "template_match", "exec_in"),
            BlueprintV2Edge("e_template_match", "resource", "template_asset", "template", "template_match", "template"),
            BlueprintV2Edge("e_capture_match", "resource", "cap_screen", "capture_source", "template_match", "capture_source"),
            BlueprintV2Edge("e_match_success_target", "exec", "template_match", "success", "target_from_match", "exec_in"),
            BlueprintV2Edge("e_match_failure_target", "exec", "template_match", "failure", "target_from_match", "exec_in"),
            BlueprintV2Edge("e_match_result_target", "data", "template_match", "result", "target_from_match", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_match", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_match", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_match", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )


def make_headless_wait_template_action_target_demo_project() -> BlueprintV2Project:
    """V4.21.0 demo: wait_template_match polling hit -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.21.0 Headless WaitTemplateMatch ActionTarget Polling Demo",
        entry_node="start",
        settings={"description": "Headless wait_template_match polls until a synthetic target appears, then routes to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_asset", "resource.template_image", "等待模板资源", Position(0, 180), {"path": "assets/headless_wait_template_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 320), {"source": "screen"}),
            BlueprintV2Node("wait_template_match", "vision.wait_template_match", "Headless 等待找图", Position(320, 0), {"threshold": 0.85, "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait", "target.from_recognition", "等待识别转目标", Position(720, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1080, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1380, 0), {"message": "headless wait_template_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(720, 180), {"message": "headless wait_template_match action target polling failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_template_match", "exec_in"),
            BlueprintV2Edge("e_template_wait", "resource", "template_asset", "template", "wait_template_match", "template"),
            BlueprintV2Edge("e_capture_wait", "resource", "cap_screen", "capture_source", "wait_template_match", "capture_source"),
            BlueprintV2Edge("e_wait_success_target", "exec", "wait_template_match", "success", "target_from_wait", "exec_in"),
            BlueprintV2Edge("e_wait_failure_log", "exec", "wait_template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_wait_result_target", "data", "wait_template_match", "result", "target_from_wait", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_wait", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_wait_template_action_target_timeout_demo_project() -> BlueprintV2Project:
    """V4.21.0 demo: wait_template_match timeout must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.21.0 Headless WaitTemplateMatch Timeout Safety Demo",
        entry_node="start",
        settings={"description": "Headless wait_template_match timeout is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_asset", "resource.template_image", "等待模板资源", Position(0, 180), {"path": "assets/headless_wait_template_action_target_template.png", "threshold": 0.85}),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 320), {"source": "screen"}),
            BlueprintV2Node("wait_template_match", "vision.wait_template_match", "Headless 等待找图 Timeout", Position(320, 0), {"threshold": 0.85, "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait", "target.from_recognition", "Timeout 转目标安全门", Position(720, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1080, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全超时路径", Position(1080, 120), {"message": "headless wait_template_match timeout safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1380, -120), {"message": "UNSAFE: timeout generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_template_match", "exec_in"),
            BlueprintV2Edge("e_template_wait", "resource", "template_asset", "template", "wait_template_match", "template"),
            BlueprintV2Edge("e_capture_wait", "resource", "cap_screen", "capture_source", "wait_template_match", "capture_source"),
            BlueprintV2Edge("e_wait_success_target", "exec", "wait_template_match", "success", "target_from_wait", "exec_in"),
            BlueprintV2Edge("e_wait_failure_target", "exec", "wait_template_match", "failure", "target_from_wait", "exec_in"),
            BlueprintV2Edge("e_wait_result_target", "data", "wait_template_match", "result", "target_from_wait", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_wait", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )

def _headless_multi_template_candidates(*, miss: bool = False) -> list[dict]:
    if miss:
        return [
            {"name": "missing_a", "path": "assets/headless_multi_template_miss_a.png", "enabled": True, "priority": 10, "threshold": 0.99},
            {"name": "missing_b", "path": "assets/headless_multi_template_miss_b.png", "enabled": True, "priority": 20, "threshold": 0.99},
        ]
    return [
        {"name": "missing_a", "path": "assets/headless_multi_template_miss_a.png", "enabled": True, "priority": 10, "threshold": 0.90},
        {"name": "target_button", "path": "assets/headless_multi_template_target.png", "enabled": True, "priority": 50, "threshold": 0.90},
        {"name": "disabled_target", "path": "assets/headless_multi_template_target.png", "enabled": False, "priority": 99, "threshold": 0.90},
    ]


def make_headless_multi_template_action_target_demo_project() -> BlueprintV2Project:
    """V4.22.0 demo: multi_template_match hit -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.22.0 Headless MultiTemplate ActionTarget Dry-run Demo",
        entry_node="start",
        settings={"description": "Headless multi_template_match selects one candidate template, then routes to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("multi_template_match", "vision.multi_template_match", "Headless 多模板", Position(320, 0), {"selection_mode": "priority_then_score", "templates": _headless_multi_template_candidates(miss=False), "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_multi", "target.from_recognition", "多模板识别转目标", Position(740, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1100, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1400, 0), {"message": "headless multi_template_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(740, 180), {"message": "headless multi_template_match action target failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_multi", "exec", "start", "success", "multi_template_match", "exec_in"),
            BlueprintV2Edge("e_capture_multi", "resource", "cap_screen", "capture_source", "multi_template_match", "capture_source"),
            BlueprintV2Edge("e_multi_success_target", "exec", "multi_template_match", "success", "target_from_multi", "exec_in"),
            BlueprintV2Edge("e_multi_failure_log", "exec", "multi_template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_multi_result_target", "data", "multi_template_match", "result", "target_from_multi", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_multi", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_multi", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_multi_template_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.22.0 demo: all multi_template candidates miss and must not create ActionTarget/input."""
    return BlueprintV2Project(
        name="V4.22.0 Headless MultiTemplate Miss Safety Demo",
        entry_node="start",
        settings={"description": "Headless multi_template_match all-miss path is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("multi_template_match", "vision.multi_template_match", "Headless 多模板 Miss", Position(320, 0), {"selection_mode": "priority_then_score", "templates": _headless_multi_template_candidates(miss=True), "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_multi", "target.from_recognition", "Miss 转目标安全门", Position(740, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1100, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1100, 120), {"message": "headless multi_template_match miss safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1400, -120), {"message": "UNSAFE: multi-template miss generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_multi", "exec", "start", "success", "multi_template_match", "exec_in"),
            BlueprintV2Edge("e_capture_multi", "resource", "cap_screen", "capture_source", "multi_template_match", "capture_source"),
            BlueprintV2Edge("e_multi_success_target", "exec", "multi_template_match", "success", "target_from_multi", "exec_in"),
            BlueprintV2Edge("e_multi_failure_target", "exec", "multi_template_match", "failure", "target_from_multi", "exec_in"),
            BlueprintV2Edge("e_multi_result_target", "data", "multi_template_match", "result", "target_from_multi", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_multi", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_multi", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_multi", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )




def make_watcher_color_headless_action_target_demo_project() -> BlueprintV2Project:
    """V4.26.0 demo: watcher.color_match hit -> monitor -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.26.0 Watcher ColorMatch Headless ActionTarget Demo",
        entry_node="start",
        settings={"description": "Watcher color headless success route: color_points resource -> watcher event -> monitor.poll_once -> target.from_watcher_event -> input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "Watcher 颜色点资源", Position(0, 400), {"space": "screen", "points": _headless_single_color_points(False)}),
            BlueprintV2Node("watch_color", "watcher.color_match", "Watcher 颜色 Headless", Position(340, 0), {"watcher_name": "color_headless_watcher", "threshold": 0.99, "mock_x": 1, "mock_y": 1, "color": "#203040", "tolerance": 4, "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(720, 0), {"monitor_name": "color_headless_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 颜色转目标", Position(1080, 0), {"watcher_name": "color_headless_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True, "offset_x": 0, "offset_y": 0}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击目标", Position(1460, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1800, 0), {"message": "watcher color headless action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1080, 180), {"message": "watcher color headless action target failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_color", "exec_in"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_screen", "capture_source", "watch_color", "capture_source"),
            BlueprintV2Edge("e_color_point_watch", "resource", "color_point", "color_points", "watch_color", "color_points"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_color", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_color", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )




def make_watcher_color_headless_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.26.1 demo: watcher.color_match miss/stale/scope safety."""
    return BlueprintV2Project(
        name="V4.26.1 Watcher ColorMatch Headless Safety Demo",
        entry_node="start",
        settings={"description": "Watcher color headless safety: miss/stale/scope-mismatched events must not create ActionTarget or execute input dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "Watcher 颜色点 Safety", Position(0, 400), {"space": "screen", "points": _headless_single_color_points(True)}),
            BlueprintV2Node("watch_color", "watcher.color_match", "Watcher 颜色 Safety", Position(340, 0), {"watcher_name": "color_headless_watcher", "threshold": 0.99, "mock_x": 1, "mock_y": 1, "color": "#203040", "tolerance": 4, "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(720, 0), {"monitor_name": "color_headless_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 颜色转目标安全门", Position(1080, 0), {"watcher_name": "color_headless_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True, "offset_x": 0, "offset_y": 0}),
            BlueprintV2Node("click_target", "input.click_target", "安全反例中不应点击", Position(1460, -100), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：成功", Position(1800, -100), {"message": "watcher color headless action target dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全拒绝", Position(1460, 160), {"message": "watcher color miss/stale/scope safety: no action target or input"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_color", "exec_in"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_screen", "capture_source", "watch_color", "capture_source"),
            BlueprintV2Edge("e_color_point_watch", "resource", "color_point", "color_points", "watch_color", "color_points"),
            BlueprintV2Edge("e_watch_poll_success", "exec", "watch_color", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_poll_failure", "exec", "watch_color", "failure", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_color", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target_event", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_target_no_event", "exec", "monitor_poll", "no_event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )

def make_watcher_multi_template_headless_action_target_demo_project() -> BlueprintV2Project:
    """V4.25.5 demo: watcher.multi_template_match hit -> monitor -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.25.5 Watcher MultiTemplate Headless ActionTarget Demo",
        entry_node="start",
        settings={"description": "Watcher multi-template headless success route: selected_template -> watcher event -> monitor.poll_once -> target.from_watcher_event -> input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_multi_template", "watcher.multi_template_match", "Watcher 多模板 Headless", Position(320, 0), {"watcher_name": "multi_template_headless_watcher", "selection_mode": "priority_then_score", "templates": _headless_multi_template_candidates(miss=False), "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(700, 0), {"monitor_name": "multi_template_headless_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 多模板转目标", Position(1060, 0), {"watcher_name": "multi_template_headless_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True, "offset_x": 0, "offset_y": 0}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击目标", Position(1440, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1780, 0), {"message": "watcher multi-template headless action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1060, 180), {"message": "watcher multi-template headless action target failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi_template", "exec_in"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_multi_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_multi_template", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_multi_template_headless_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.25.6 demo: watcher.multi_template_match miss/stale/scope safety."""
    return BlueprintV2Project(
        name="V4.25.6 Watcher MultiTemplate Headless Safety Demo",
        entry_node="start",
        settings={"description": "Watcher multi-template headless safety: miss/stale/scope-mismatched events must not create ActionTarget or execute input dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("watch_multi_template", "watcher.multi_template_match", "Watcher 多模板 Safety", Position(320, 0), {"watcher_name": "multi_template_headless_watcher", "selection_mode": "priority_then_score", "templates": _headless_multi_template_candidates(miss=True), "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(700, 0), {"monitor_name": "multi_template_headless_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 多模板转目标", Position(1060, 0), {"watcher_name": "multi_template_headless_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True, "offset_x": 0, "offset_y": 0}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击目标", Position(1440, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1780, 0), {"message": "watcher multi-template safety unexpected input"}),
            BlueprintV2Node("log_fail", "core.log", "日志：安全拒绝", Position(1060, 180), {"message": "watcher multi-template miss/stale/scope safety: no action target or input"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi_template", "exec_in"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_multi_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_multi_template", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )

def make_headless_wait_multi_template_action_target_demo_project() -> BlueprintV2Project:
    """V4.22.1 demo: wait_multi_template_match polling hit -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.22.1 Headless WaitMultiTemplate ActionTarget Polling Demo",
        entry_node="start",
        settings={"description": "Headless wait_multi_template_match waits for any candidate template, then routes to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("wait_multi_template_match", "vision.wait_multi_template_match", "Headless 等待多模板", Position(320, 0), {"selection_mode": "priority_then_score", "templates": _headless_multi_template_candidates(miss=False), "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait_multi", "target.from_recognition", "等待多模板识别转目标", Position(780, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1160, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1460, 0), {"message": "headless wait_multi_template_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(780, 180), {"message": "headless wait_multi_template_match action target polling failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_multi", "exec", "start", "success", "wait_multi_template_match", "exec_in"),
            BlueprintV2Edge("e_capture_wait_multi", "resource", "cap_screen", "capture_source", "wait_multi_template_match", "capture_source"),
            BlueprintV2Edge("e_wait_multi_success_target", "exec", "wait_multi_template_match", "success", "target_from_wait_multi", "exec_in"),
            BlueprintV2Edge("e_wait_multi_failure_log", "exec", "wait_multi_template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_wait_multi_result_target", "data", "wait_multi_template_match", "result", "target_from_wait_multi", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_multi", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_wait_multi", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_multi", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_wait_multi_template_action_target_timeout_demo_project() -> BlueprintV2Project:
    """V4.22.1 demo: wait_multi_template_match timeout must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.22.1 Headless WaitMultiTemplate Timeout Safety Demo",
        entry_node="start",
        settings={"description": "Headless wait_multi_template_match timeout is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("wait_multi_template_match", "vision.wait_multi_template_match", "Headless 等待多模板 Timeout", Position(320, 0), {"selection_mode": "priority_then_score", "templates": _headless_multi_template_candidates(miss=False), "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait_multi", "target.from_recognition", "Timeout 转目标安全门", Position(780, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1160, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全超时路径", Position(1160, 120), {"message": "headless wait_multi_template_match timeout safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1460, -120), {"message": "UNSAFE: wait-multi-template timeout generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_multi", "exec", "start", "success", "wait_multi_template_match", "exec_in"),
            BlueprintV2Edge("e_capture_wait_multi", "resource", "cap_screen", "capture_source", "wait_multi_template_match", "capture_source"),
            BlueprintV2Edge("e_wait_multi_success_target", "exec", "wait_multi_template_match", "success", "target_from_wait_multi", "exec_in"),
            BlueprintV2Edge("e_wait_multi_failure_target", "exec", "wait_multi_template_match", "failure", "target_from_wait_multi", "exec_in"),
            BlueprintV2Edge("e_wait_multi_result_target", "data", "wait_multi_template_match", "result", "target_from_wait_multi", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_multi", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_wait_multi", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_multi", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )




def _headless_single_color_points(miss: bool = False) -> list[dict[str, object]]:
    return [
        {
            "name": "sample",
            "x": 370,
            "y": 213,
            "color": "#203040" if miss else "#F0AA5A",
            "tolerance": 4,
            "enabled": True,
        }
    ]

def make_headless_color_action_target_demo_project() -> BlueprintV2Project:
    """V4.23.0 demo: single-point color_match hit -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.23.0 Headless ColorMatch ActionTarget Dry-run Demo",
        entry_node="start",
        settings={"description": "Headless color_match checks one configured screen sample point, then routes to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "颜色点资源", Position(0, 400), {"space": "screen", "points": _headless_single_color_points(False)}),
            BlueprintV2Node("color_match", "vision.color_match", "Headless 颜色点", Position(320, 0), {"threshold": 0.99, "mock_x": 1, "mock_y": 1, "color": "#203040", "tolerance": 4, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_color", "target.from_recognition", "颜色识别转目标", Position(720, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1080, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1380, 0), {"message": "headless color_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(720, 180), {"message": "headless color_match action target dry-run failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match", "exec_in"),
            BlueprintV2Edge("e_capture_color", "resource", "cap_screen", "capture_source", "color_match", "capture_source"),
            BlueprintV2Edge("e_color_point_color", "resource", "color_point", "color_points", "color_match", "color_points"),
            BlueprintV2Edge("e_color_success_target", "exec", "color_match", "success", "target_from_color", "exec_in"),
            BlueprintV2Edge("e_color_failure_log", "exec", "color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_color_result_target", "data", "color_match", "result", "target_from_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_color_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.23.0 demo: color_match miss must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.23.0 Headless ColorMatch Miss Safety Demo",
        entry_node="start",
        settings={"description": "Headless color_match miss is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "颜色点资源 Miss", Position(0, 400), {"space": "screen", "points": _headless_single_color_points(True)}),
            BlueprintV2Node("color_match", "vision.color_match", "Headless 颜色点 Miss", Position(320, 0), {"threshold": 0.99, "mock_x": 370, "mock_y": 213, "color": "#F0AA5A", "tolerance": 4, "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_color", "target.from_recognition", "Miss 转目标安全门", Position(720, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1080, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1080, 120), {"message": "headless color_match miss safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1380, -120), {"message": "UNSAFE: color miss generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_color", "exec", "start", "success", "color_match", "exec_in"),
            BlueprintV2Edge("e_capture_color", "resource", "cap_screen", "capture_source", "color_match", "capture_source"),
            BlueprintV2Edge("e_color_point_color", "resource", "color_point", "color_points", "color_match", "color_points"),
            BlueprintV2Edge("e_color_success_target", "exec", "color_match", "success", "target_from_color", "exec_in"),
            BlueprintV2Edge("e_color_failure_target", "exec", "color_match", "failure", "target_from_color", "exec_in"),
            BlueprintV2Edge("e_color_result_target", "data", "color_match", "result", "target_from_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_color", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )


def _headless_multi_color_points(miss: bool = False) -> list[dict[str, object]]:
    if miss:
        return [
            {"name": "anchor", "x": 370, "y": 213, "color": "#203040"},
            {"name": "guard_a", "x": 384, "y": 226, "color": "#67D39E"},
            {"name": "guard_b", "x": 356, "y": 202, "color": "#2F80ED"},
        ]
    return [
        {"name": "anchor", "x": 370, "y": 213, "color": "#F0AA5A"},
        {"name": "guard_a", "x": 384, "y": 226, "color": "#67D39E"},
        {"name": "guard_b", "x": 356, "y": 202, "color": "#2F80ED"},
    ]


def make_watcher_multi_color_headless_action_target_demo_project() -> BlueprintV2Project:
    """V4.26.2 demo: watcher.multi_color_match hit -> monitor -> ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.26.2 Watcher MultiColor Headless ActionTarget Demo",
        entry_node="start",
        settings={"description": "Watcher multi-color headless success route: color_point_set -> all-points match -> first-point anchor watcher event -> monitor.poll_once -> target.from_watcher_event -> input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("colors", "resource.color_point_set", "Watcher 多点颜色资源", Position(0, 400), {"space": "screen", "points": _headless_multi_color_points(False)}),
            BlueprintV2Node("watch_multi_color", "watcher.multi_color_match", "Watcher 多点颜色 Headless", Position(340, 0), {"watcher_name": "multi_color_headless_watcher", "threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(760, 0), {"monitor_name": "multi_color_headless_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 多点颜色转目标", Position(1120, 0), {"watcher_name": "multi_color_headless_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True, "offset_x": 0, "offset_y": 0}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击锚点", Position(1500, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1840, 0), {"message": "watcher multi-color headless action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(1120, 180), {"message": "watcher multi-color headless action target failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi_color", "exec_in"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_screen", "capture_source", "watch_multi_color", "capture_source"),
            BlueprintV2Edge("e_colors_watch", "resource", "colors", "color_points", "watch_multi_color", "color_points"),
            BlueprintV2Edge("e_watch_poll", "exec", "watch_multi_color", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_fail", "exec", "watch_multi_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi_color", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_fail", "exec", "monitor_poll", "no_event", "log_fail", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_watcher", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_watcher_multi_color_headless_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.26.3 demo: watcher.multi_color_match miss/stale/scope safety."""
    return BlueprintV2Project(
        name="V4.26.3 Watcher MultiColor Headless Safety Demo",
        entry_node="start",
        settings={"description": "Watcher multi-color headless safety: miss/stale/scope-mismatched events must not create ActionTarget or execute input dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("colors", "resource.color_point_set", "Watcher 多点颜色 Safety", Position(0, 400), {"space": "screen", "points": _headless_multi_color_points(True)}),
            BlueprintV2Node("watch_multi_color", "watcher.multi_color_match", "Watcher 多点颜色 Safety", Position(340, 0), {"watcher_name": "multi_color_headless_watcher", "threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen", "timeout": 0.0, "interval": 0.0, "stable_hits": 1}),
            BlueprintV2Node("monitor_poll", "monitor.poll_once", "Monitor 单次轮询", Position(760, 0), {"monitor_name": "multi_color_headless_monitor"}),
            BlueprintV2Node("target_from_watcher", "target.from_watcher_event", "Watcher 多点颜色转目标安全门", Position(1120, 0), {"watcher_name": "multi_color_headless_watcher", "anchor": "center", "coordinate_space": "source", "require_event": True, "offset_x": 0, "offset_y": 0}),
            BlueprintV2Node("click_target", "input.click_target", "安全反例中不应点击", Position(1500, -100), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：成功", Position(1840, -100), {"message": "watcher multi-color headless action target dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全拒绝", Position(1500, 160), {"message": "watcher multi-color miss/stale/scope safety: no action target or input"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch_multi_color", "exec_in"),
            BlueprintV2Edge("e_capture_watch", "resource", "cap_screen", "capture_source", "watch_multi_color", "capture_source"),
            BlueprintV2Edge("e_colors_watch", "resource", "colors", "color_points", "watch_multi_color", "color_points"),
            BlueprintV2Edge("e_watch_poll_success", "exec", "watch_multi_color", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_poll_failure", "exec", "watch_multi_color", "failure", "monitor_poll", "exec_in"),
            BlueprintV2Edge("e_watch_result_poll", "data", "watch_multi_color", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("e_poll_target_event", "exec", "monitor_poll", "event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_target_no_event", "exec", "monitor_poll", "no_event", "target_from_watcher", "exec_in"),
            BlueprintV2Edge("e_poll_result_target", "data", "monitor_poll", "result", "target_from_watcher", "watcher_result"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_watcher", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_watcher", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_watcher", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_multi_color_action_target_demo_project() -> BlueprintV2Project:
    """V4.23.1 demo: multi_color_match all-points hit -> anchor ActionTarget -> dry-run click."""
    return BlueprintV2Project(
        name="V4.23.1 Headless MultiColorMatch ActionTarget Dry-run Demo",
        entry_node="start",
        settings={"description": "Headless multi_color_match validates multiple configured screen sample points, then routes the first point/anchor to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集", Position(0, 400), {"space": "screen", "points": _headless_multi_color_points(False)}),
            BlueprintV2Node("multi_color_match", "vision.multi_color_match", "Headless 多颜色点", Position(320, 0), {"threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_multi_color", "target.from_recognition", "多颜色识别转目标", Position(760, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1160, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1460, 0), {"message": "headless multi_color_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(760, 180), {"message": "headless multi_color_match action target dry-run failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_multi_color", "exec", "start", "success", "multi_color_match", "exec_in"),
            BlueprintV2Edge("e_capture_multi_color", "resource", "cap_screen", "capture_source", "multi_color_match", "capture_source"),
            BlueprintV2Edge("e_colors_multi_color", "resource", "colors", "color_points", "multi_color_match", "color_points"),
            BlueprintV2Edge("e_multi_color_success_target", "exec", "multi_color_match", "success", "target_from_multi_color", "exec_in"),
            BlueprintV2Edge("e_multi_color_failure_log", "exec", "multi_color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_multi_color_result_target", "data", "multi_color_match", "result", "target_from_multi_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_multi_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_multi_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_multi_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_multi_color_action_target_miss_demo_project() -> BlueprintV2Project:
    """V4.23.1 demo: multi_color_match miss must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.23.1 Headless MultiColorMatch Miss Safety Demo",
        entry_node="start",
        settings={"description": "Headless multi_color_match miss is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集 Miss", Position(0, 400), {"space": "screen", "points": _headless_multi_color_points(True)}),
            BlueprintV2Node("multi_color_match", "vision.multi_color_match", "Headless 多颜色点 Miss", Position(320, 0), {"threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen"}),
            BlueprintV2Node("target_from_multi_color", "target.from_recognition", "Miss 转目标安全门", Position(760, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1160, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1160, 120), {"message": "headless multi_color_match miss safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1460, -120), {"message": "UNSAFE: multi-color miss generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_multi_color", "exec", "start", "success", "multi_color_match", "exec_in"),
            BlueprintV2Edge("e_capture_multi_color", "resource", "cap_screen", "capture_source", "multi_color_match", "capture_source"),
            BlueprintV2Edge("e_colors_multi_color", "resource", "colors", "color_points", "multi_color_match", "color_points"),
            BlueprintV2Edge("e_multi_color_success_target", "exec", "multi_color_match", "success", "target_from_multi_color", "exec_in"),
            BlueprintV2Edge("e_multi_color_failure_target", "exec", "multi_color_match", "failure", "target_from_multi_color", "exec_in"),
            BlueprintV2Edge("e_multi_color_result_target", "data", "multi_color_match", "result", "target_from_multi_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_multi_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_multi_color", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_multi_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )


def make_headless_wait_color_action_target_demo_project() -> BlueprintV2Project:
    """V4.23.2 demo: wait_color_match polls until the configured color point appears, then clicks anchor in dry-run."""
    return BlueprintV2Project(
        name="V4.23.2 Headless WaitColorMatch ActionTarget Polling Demo",
        entry_node="start",
        settings={"description": "Headless wait_color_match polls synthetic frames until the configured screen sample point matches, then routes it to target.from_recognition and input.click_target dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "颜色点资源", Position(0, 400), {"space": "screen", "points": _headless_single_color_points(False)}),
            BlueprintV2Node("wait_color_match", "vision.wait_color_match", "Headless 等待颜色点", Position(320, 0), {"threshold": 0.99, "mock_x": 370, "mock_y": 213, "color": "#203040", "tolerance": 4, "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait_color", "target.from_recognition", "等待颜色转目标", Position(760, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1160, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1460, 0), {"message": "headless wait_color_match action target dry-run ok"}),
            BlueprintV2Node("log_fail", "core.log", "日志：失败", Position(760, 180), {"message": "headless wait_color_match action target dry-run failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_color", "exec", "start", "success", "wait_color_match", "exec_in"),
            BlueprintV2Edge("e_capture_wait_color", "resource", "cap_screen", "capture_source", "wait_color_match", "capture_source"),
            BlueprintV2Edge("e_color_point_wait_color", "resource", "color_point", "color_points", "wait_color_match", "color_points"),
            BlueprintV2Edge("e_wait_color_success_target", "exec", "wait_color_match", "success", "target_from_wait_color", "exec_in"),
            BlueprintV2Edge("e_wait_color_failure_log", "exec", "wait_color_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_wait_color_result_target", "data", "wait_color_match", "result", "target_from_wait_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_wait_color", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_wait_color_action_target_timeout_demo_project() -> BlueprintV2Project:
    """V4.23.2 demo: wait_color_match timeout must not create ActionTarget or input dry-run."""
    return BlueprintV2Project(
        name="V4.23.2 Headless WaitColorMatch Timeout Safety Demo",
        entry_node="start",
        settings={"description": "Headless wait_color_match timeout is deliberately routed into target.from_recognition to prove require_match=True prevents stale ActionTarget/input reuse."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 220), {"source": "screen"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "颜色点资源 Timeout", Position(0, 400), {"space": "screen", "points": _headless_single_color_points(False)}),
            BlueprintV2Node("wait_color_match", "vision.wait_color_match", "Headless 等待颜色 Timeout", Position(320, 0), {"threshold": 0.99, "mock_x": 370, "mock_y": 213, "color": "#203040", "tolerance": 4, "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            BlueprintV2Node("target_from_wait_color", "target.from_recognition", "Timeout 转目标安全门", Position(760, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "不应执行点击", Position(1160, -120), {"button": "left"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全失败路径", Position(1160, 120), {"message": "headless wait_color_match timeout safety: no input executed"}),
            BlueprintV2Node("log_unsafe", "core.log", "日志：不应到达", Position(1460, -120), {"message": "UNSAFE: wait color timeout generated a click target"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait_color", "exec", "start", "success", "wait_color_match", "exec_in"),
            BlueprintV2Edge("e_capture_wait_color", "resource", "cap_screen", "capture_source", "wait_color_match", "capture_source"),
            BlueprintV2Edge("e_color_point_wait_color", "resource", "color_point", "color_points", "wait_color_match", "color_points"),
            BlueprintV2Edge("e_wait_color_success_target", "exec", "wait_color_match", "success", "target_from_wait_color", "exec_in"),
            BlueprintV2Edge("e_wait_color_failure_target", "exec", "wait_color_match", "failure", "target_from_wait_color", "exec_in"),
            BlueprintV2Edge("e_wait_color_result_target", "data", "wait_color_match", "result", "target_from_wait_color", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_color", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_wait_color", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_color", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_unsafe", "exec", "click_target", "success", "log_unsafe", "exec_in"),
        ],
    )


def make_headless_condition_group_action_target_demo_project() -> BlueprintV2Project:
    """V4.24.0 demo: ConditionGroup consumes upgraded recognition predicates and clicks selected color case."""
    return BlueprintV2Project(
        name="V4.24.0 Headless ConditionGroup ActionTarget Demo",
        entry_node="start",
        settings={"description": "ConditionGroup evaluates external predicate adapters from template/color probes; template misses, color hits, and the selected recognition routes to ActionTarget dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 280), {"source": "screen"}),
            BlueprintV2Node("template_res", "resource.template_image", "模板资源：miss", Position(0, -260), {"path": "assets/condition_group_missing.png"}),
            BlueprintV2Node("color_point", "resource.color_point_set", "颜色点资源：hit", Position(0, 460), {"space": "screen", "points": _headless_single_color_points(False)}),
            BlueprintV2Node("template_match", "vision.template_match", "模板条件：miss", Position(300, -220), {"threshold": 0.99, "coordinate_space": "screen"}),
            BlueprintV2Node("template_predicate", "condition.from_recognition", "模板识别转条件", Position(620, -220), {"min_score": 0.99, "require_match": True, "emit_action_target": True, "coordinate_space": "source"}),
            BlueprintV2Node("color_match", "vision.color_match", "颜色条件：hit", Position(300, 120), {"threshold": 0.99, "mock_x": 1, "mock_y": 1, "color": "#203040", "tolerance": 4, "coordinate_space": "screen"}),
            BlueprintV2Node("color_predicate", "condition.from_recognition", "颜色识别转条件", Position(620, 120), {"min_score": 0.99, "require_match": True, "emit_action_target": True, "coordinate_space": "source"}),
            BlueprintV2Node("condition_group", "logic.condition_group", "Headless 条件组", Position(960, 0), {"evaluation_mode": "order", "case_1_enabled": True, "case_1_name": "template_miss", "case_1_type": "bool", "case_2_enabled": True, "case_2_name": "color_hit", "case_2_type": "bool", "case_3_enabled": False, "case_4_enabled": False, "case_5_enabled": False}),
            BlueprintV2Node("target_from_condition", "target.from_recognition", "条件组识别转目标", Position(1320, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1680, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1980, 0), {"message": "headless condition_group action target dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全路径", Position(1320, 200), {"message": "headless condition_group none safety: no input executed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_group", "exec", "start", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_template_res", "resource", "template_res", "template", "template_match", "template"),
            BlueprintV2Edge("e_cap_template", "resource", "cap_screen", "capture_source", "template_match", "capture_source"),
            BlueprintV2Edge("e_template_result_predicate", "data", "template_match", "result", "template_predicate", "recognition"),
            BlueprintV2Edge("e_color_point", "resource", "color_point", "color_points", "color_match", "color_points"),
            BlueprintV2Edge("e_cap_color", "resource", "cap_screen", "capture_source", "color_match", "capture_source"),
            BlueprintV2Edge("e_color_result_predicate", "data", "color_match", "result", "color_predicate", "recognition"),
            BlueprintV2Edge("e_template_predicate_group", "data", "template_predicate", "result", "condition_group", "case_1_bool"),
            BlueprintV2Edge("e_color_predicate_group", "data", "color_predicate", "result", "condition_group", "case_2_bool"),
            BlueprintV2Edge("e_group_case2_target", "exec", "condition_group", "case_2", "target_from_condition", "exec_in"),
            BlueprintV2Edge("e_group_none_safe", "exec", "condition_group", "none_matched", "log_safe", "exec_in"),
            BlueprintV2Edge("e_group_result_target", "data", "condition_group", "recognition_result", "target_from_condition", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_condition", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_condition", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_condition", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_condition_group_none_demo_project() -> BlueprintV2Project:
    project = make_headless_condition_group_action_target_demo_project()
    project.name = "V4.24.0 Headless ConditionGroup None Safety Demo"
    project.settings["description"] = "ConditionGroup evaluates external predicate adapters where all cases miss; none_matched must not create ActionTarget/input."
    for node in project.nodes:
        if node.id == "color_point":
            node.title = "颜色点资源：miss"
            node.params["points"] = _headless_single_color_points(True)
        if node.id == "condition_group":
            node.params["case_2_name"] = "color_miss"
    project.edges = [e for e in project.edges if e.id != "e_group_none_safe"] + [BlueprintV2Edge("e_group_none_target", "exec", "condition_group", "none_matched", "target_from_condition", "exec_in")]
    return project


def make_headless_wait_any_action_target_demo_project() -> BlueprintV2Project:
    """V4.24.0 demo: WaitAny polls upgraded recognition predicates until multi-color condition appears."""
    return BlueprintV2Project(
        name="V4.24.0 Headless WaitAny ActionTarget Demo",
        entry_node="start",
        settings={"description": "WaitAny polls external predicate adapters; template misses early, multi-color hits on the final attempt and routes to ActionTarget dry-run."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("cap_screen", "resource.capture_source", "截图源：screen", Position(0, 280), {"source": "screen"}),
            BlueprintV2Node("template_res", "resource.template_image", "模板资源：miss", Position(0, -260), {"path": "assets/wait_any_missing.png"}),
            BlueprintV2Node("colors", "resource.color_point_set", "颜色点集：hit", Position(0, 460), {"space": "screen", "points": _headless_multi_color_points(False)}),
            BlueprintV2Node("template_match", "vision.template_match", "模板条件：miss", Position(300, -220), {"threshold": 0.99, "coordinate_space": "screen"}),
            BlueprintV2Node("template_predicate", "condition.from_recognition", "模板识别转条件", Position(620, -220), {"min_score": 0.99, "require_match": True, "emit_action_target": True, "coordinate_space": "source"}),
            BlueprintV2Node("multi_color_match", "vision.multi_color_match", "多点颜色条件：hit", Position(300, 120), {"threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen"}),
            BlueprintV2Node("multi_color_predicate", "condition.from_recognition", "多点颜色识别转条件", Position(620, 120), {"min_score": 0.99, "require_match": True, "emit_action_target": True, "coordinate_space": "source"}),
            BlueprintV2Node("wait_any", "logic.wait_any", "Headless 等待任意条件", Position(960, 0), {"evaluation_mode": "order", "timeout_ms": 200, "interval_ms": 1, "max_attempts": 3, "condition_1_enabled": True, "condition_1_name": "template_miss", "condition_1_type": "bool", "condition_2_enabled": True, "condition_2_name": "multi_color_hit", "condition_2_type": "bool", "condition_3_enabled": False, "condition_4_enabled": False, "condition_5_enabled": False}),
            BlueprintV2Node("target_from_wait_any", "target.from_recognition", "WaitAny 识别转目标", Position(1320, 0), {"anchor": "center", "offset_x": 0, "offset_y": 0, "coordinate_space": "source", "require_match": True}),
            BlueprintV2Node("click_target", "input.click_target", "Dry-run 点击", Position(1680, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "日志：完成", Position(1980, 0), {"message": "headless wait_any action target dry-run ok"}),
            BlueprintV2Node("log_safe", "core.log", "日志：安全路径", Position(1320, 200), {"message": "headless wait_any timeout safety: no input executed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_any", "exec_in"),
            BlueprintV2Edge("e_template_res", "resource", "template_res", "template", "template_match", "template"),
            BlueprintV2Edge("e_cap_template", "resource", "cap_screen", "capture_source", "template_match", "capture_source"),
            BlueprintV2Edge("e_template_result_predicate", "data", "template_match", "result", "template_predicate", "recognition"),
            BlueprintV2Edge("e_colors", "resource", "colors", "color_points", "multi_color_match", "color_points"),
            BlueprintV2Edge("e_cap_multi_color", "resource", "cap_screen", "capture_source", "multi_color_match", "capture_source"),
            BlueprintV2Edge("e_multi_color_result_predicate", "data", "multi_color_match", "result", "multi_color_predicate", "recognition"),
            BlueprintV2Edge("e_template_predicate_wait", "data", "template_predicate", "result", "wait_any", "condition_1_bool"),
            BlueprintV2Edge("e_multi_color_predicate_wait", "data", "multi_color_predicate", "result", "wait_any", "condition_2_bool"),
            BlueprintV2Edge("e_wait_success_target", "exec", "wait_any", "success", "target_from_wait_any", "exec_in"),
            BlueprintV2Edge("e_wait_timeout_safe", "exec", "wait_any", "timeout", "log_safe", "exec_in"),
            BlueprintV2Edge("e_wait_result_target", "data", "wait_any", "recognition_result", "target_from_wait_any", "recognition"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_wait_any", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_safe", "exec", "target_from_wait_any", "failure", "log_safe", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_wait_any", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def make_headless_wait_any_timeout_demo_project() -> BlueprintV2Project:
    project = make_headless_wait_any_action_target_demo_project()
    project.name = "V4.24.0 Headless WaitAny Timeout Safety Demo"
    project.settings["description"] = "WaitAny polls external predicate adapters where all conditions miss; timeout must not create ActionTarget/input."
    for node in project.nodes:
        if node.id == "colors":
            node.title = "颜色点集：timeout"
            node.params["points"] = _headless_multi_color_points(True)
        if node.id == "wait_any":
            node.params["condition_2_name"] = "multi_color_timeout"
    project.edges = [e for e in project.edges if e.id != "e_wait_timeout_safe"] + [BlueprintV2Edge("e_wait_timeout_target", "exec", "wait_any", "timeout", "target_from_wait_any", "exec_in")]
    return project


def make_headless_condition_group_priority_demo_project() -> BlueprintV2Project:
    """V4.24.1 demo: ConditionGroup priority mode chooses the high-priority color case when multiple cases match."""
    project = make_headless_condition_group_action_target_demo_project()
    project.name = "V4.24.1 Headless ConditionGroup Priority Determinism Demo"
    project.settings["description"] = "ConditionGroup priority mode has template and color predicates both matched; the high-priority color case_2 must determine branch, RecognitionResult, ActionTarget and dry-run input."
    for node in project.nodes:
        if node.id == "condition_group":
            node.params.update({
                "evaluation_mode": "priority",
                "case_1_name": "template_low_priority_hit",
                "case_1_priority": 10,
                "case_2_name": "color_high_priority_hit",
                "case_2_priority": 90,
            })
        if node.id == "template_match":
            node.title = "模板条件：低优先级 hit"
        if node.id == "color_match":
            node.title = "颜色条件：高优先级 hit"
    if not any(e.id == "e_group_case1_wrong" for e in project.edges):
        project.nodes.append(BlueprintV2Node("log_wrong_case1", "core.log", "日志：不应选择 case_1", Position(1320, -200), {"message": "UNSAFE: condition_group selected low-priority case_1"}))
        project.edges.append(BlueprintV2Edge("e_group_case1_wrong", "exec", "condition_group", "case_1", "log_wrong_case1", "exec_in"))
    return project


def make_headless_wait_any_priority_demo_project() -> BlueprintV2Project:
    """V4.24.1 demo: WaitAny priority mode chooses the high-priority multi-color condition when multiple conditions match in one attempt."""
    project = make_headless_wait_any_action_target_demo_project()
    project.name = "V4.24.1 Headless WaitAny Priority Determinism Demo"
    project.settings["description"] = "WaitAny priority mode can see template and multi-color conditions match in the same polling attempt; the high-priority multi-color condition must determine RecognitionResult, ActionTarget and dry-run input."
    for node in project.nodes:
        if node.id == "wait_any":
            node.params.update({
                "evaluation_mode": "priority",
                "condition_1_name": "template_low_priority_hit",
                "condition_1_priority": 10,
                "condition_2_name": "multi_color_high_priority_hit",
                "condition_2_priority": 90,
            })
        if node.id == "template_match":
            node.title = "模板条件：低优先级同轮 hit"
        if node.id == "multi_color_match":
            node.title = "多点颜色条件：高优先级同轮 hit"
    return project


def make_global_watcher_contract_demo_project() -> BlueprintV2Project:
    """V4.34.3 demo: project-level Global Watcher definition without scheduler execution."""
    return BlueprintV2Project(
        name="V4.34.3 Global Watcher Contract Demo",
        entry_node="start",
        settings={
            "description": "Global Watcher Contract + UI demo. The project-level definition references a watcher.* node; scheduler remains disabled.",
            "global_watcher_contract": "global_watcher_contract_v0_1",
            "global_watcher_scheduler_enabled": False,
        },
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "watch_disconnect",
                "watcher.template_match",
                "观察：断线提示",
                Position(340, 0),
                {
                    "watcher_name": "disconnect_prompt_probe",
                    "threshold": 0.90,
                    "timeout": 0.0,
                    "interval": 0.0,
                    "stable_hits": 1,
                    "scope": "global",
                    "scope_policy": "global_only",
                },
            ),
            BlueprintV2Node(
                "recover_log",
                "core.log",
                "恢复入口占位",
                Position(760, 0),
                {"message": "Global Watcher scheduler is not enabled in V4.34.3"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_start_log", "exec", "start", "success", "recover_log", "exec_in"),
        ],
        watchers=[
            BlueprintV2Watcher(
                id="global_watcher_disconnect",
                name="全局断线提示",
                enabled=True,
                watch_node="watch_disconnect",
                action="jump",
                target_node="recover_log",
                priority=90,
                scope="global",
                interval_ms=300,
                stable_hits=2,
                cooldown_ms=3000,
                rearm_on_disappear=True,
                max_event_age_ms=1000,
                startup_policy="with_run",
                note="契约/UI 示例；V4.34.4 之前不会启动后台轮询或改变运行路由。",
            )
        ],
    )
