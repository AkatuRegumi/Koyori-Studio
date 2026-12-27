"""Read-only presentation of existing observation receipts; no observation authority."""
import time
from automation_studio.scene_state_source import project_scene_state_age_validity


def scene_text(scene):
    rows = []
    for name, value in scene.get("text", {}).items():
        if isinstance(value, dict) and "value" in value:
            rows.append(f"{name}: {str(value['value'])[:500]} · 置信度 {value.get('confidence', '未提供')}")
    return "\n".join(rows) or "无文字识别记录"


def observation_summary(result):
    scene = result.get("scene_state", {})
    perception = scene.get("perception", {})
    frame = perception.get("frame_manifest", {})
    lines = [f"本次观察：{result.get('reason') or result.get('error') or '未提供结果代码'}"]
    if result.get("ok") is False:
        lines.append("观察未成功；保留原错误，不表示捕获或 OCR 成功。")
    elif perception.get("capture_idle") is True:
        lines.append("观察周期完成，但未获取新图像帧；本次没有新的 OCR 事实。")
        lines.append(f"Capture Idle：{perception.get('capture_idle_reason', '未提供')}")
    elif frame:
        lines.extend([f"本次取得 Frame：{frame.get('frame_id', '未提供')}", scene_text(scene)])
    else:
        lines.append("本次未提供有效 Frame；不能据周期完成或累计次数宣称识别成功。")
    lines.append(f"原观察时间 / 过期时间：{scene.get('observed_at_ms', '未提供')} / {scene.get('expires_at_ms', '未提供')}")
    health = perception.get("capture_health", {})
    lines.append(f"Capture Health：{health.get('status', 'UNKNOWN')} · 请求后真实采样：{health.get('fresh_capture', '未证实')} · 像素变化：{health.get('visual_change', 'UNKNOWN')}")
    if perception.get("capture_idle"):
        lines.append("本次无新帧；单次 Idle 不能证明采集链健康，也不能直接判定故障。")
    return "\n".join(lines)


def historical_observation_summary(environment):
    scene = environment.get("last_observation", {})
    frame = scene.get("perception", {}).get("frame_manifest", {})
    attempt = environment.get("last_observation_attempt", {})
    lines = [f"观察来源：{environment.get('source_blueprint_path') or '尚未配置'}",
        f"模式：{environment.get('configured_mode', '未知')} / {environment.get('effective_mode', '未知')}"]
    if attempt.get("capture_idle"):
        lines.append("最近周期：Capture Idle，没有新帧/新 OCR；下列记录仅为历史。")
    if frame:
        validity = project_scene_state_age_validity(scene, now_ms=time.monotonic() * 1000)
        lines.extend([f"最近有效 Frame：{frame.get('frame_id')} · {'原证据已过期' if not validity.is_current else '仍在原TTL内'}",
            "历史事实可用（不是本次新捕获，也不是执行授权）：", scene_text(scene),
            f"原时间 / TTL截止：{scene.get('observed_at_ms')} / {scene.get('expires_at_ms')}"])
        if scene.get("facts"):
            lines.append(f"结构化事实：{str(scene['facts'])[:500]}")
    else:
        lines.append("当前没有有效观察历史。请通过原只读观察入口取得真实语义；不要发起收费请求来补画面。")
    lines.append(f"诊断：{attempt.get('reason') or environment.get('last_error') or '无报告错误'}")
    return "\n".join(lines)
