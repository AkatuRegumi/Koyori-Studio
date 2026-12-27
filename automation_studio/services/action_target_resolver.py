from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
import random
import time


@dataclass
class ActionTargetResult:
    """Resolved target for an input action.

    V4.13.2 keeps the resolver dry-run friendly while adding the first
    coordinate lifecycle guard: RecognitionResult targets can be rejected when
    their timestamp is older than max_age_ms.  InputService still decides
    whether a backend sends real input or records a dry-run.
    """

    ok: bool
    target_mode: str = "explicit"
    coordinate_space: str = "screen"
    requested_xy: dict[str, int] | None = None
    resolved_xy: dict[str, int] | None = None
    source: str = ""
    recognition_node_id: str = ""
    frame_id: int | None = None
    timestamp: str = ""
    recognition_age_ms: float | None = None
    max_age_ms: float | None = None
    expired: bool = False
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    elapsed_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ActionTargetResolver:
    """Resolve click/move targets from explicit params or RecognitionResult v0."""

    RECOGNITION_TARGET_MODES = {
        "connected_target_center",
        "connected_target_box_center",
        "last_recognition_center",
        "recognition_node_center",
        "recognition_node_box_center",
    }

    def resolve(
        self,
        params: dict[str, Any],
        recognition_results: dict[str, dict[str, Any]] | None = None,
        *,
        default_coordinate_space: str = "screen",
    ) -> ActionTargetResult:
        started = time.perf_counter()
        recognition_results = recognition_results or {}
        target_mode = str(params.get("target_mode", "explicit") or "explicit")
        coordinate_space = str(params.get("coordinate_space", default_coordinate_space) or default_coordinate_space)
        warnings: list[str] = []
        metadata: dict[str, Any] = {}
        if params.get("__target_binding_node"):
            metadata["target_binding"] = {
                "source_node": str(params.get("__target_binding_node", "") or ""),
                "source_port": str(params.get("__target_binding_port", "") or ""),
                "source_type": str(params.get("__target_binding_type", "") or ""),
            }

        def done(result: ActionTargetResult) -> ActionTargetResult:
            result.elapsed_ms = (time.perf_counter() - started) * 1000.0
            return result

        if target_mode in {"", "explicit", "fixed_xy"}:
            x = int(params.get("x", 0) or 0)
            y = int(params.get("y", 0) or 0)
            point = self._apply_offsets_and_random(params, x, y, warnings)
            return done(
                ActionTargetResult(
                    ok=True,
                    target_mode="explicit",
                    coordinate_space=coordinate_space,
                    requested_xy={"x": x, "y": y},
                    resolved_xy={"x": int(point[0]), "y": int(point[1])},
                    source="explicit_xy",
                    warnings=warnings,
                    metadata=metadata,
                )
            )

        # V4.15.8.6 Strict Runtime Contract:
        # RuntimePlan target-derived input nodes (click_target/move_to_target
        # and complex target input nodes) pass an already-resolved
        # action_target_v1 payload through the input bridge as x/y plus
        # metadata["action_target"].  This is not a conversion mode and must
        # not fall back to legacy RecognitionResult target_mode parsing.
        if target_mode == "action_target_v1":
            raw_x = params.get("x", None)
            raw_y = params.get("y", None)
            if raw_x is None or raw_y is None:
                return done(
                    ActionTargetResult(
                        ok=False,
                        target_mode="action_target_v1",
                        coordinate_space=coordinate_space,
                        error="ActionTarget v1 input requires resolved x/y before OutputBackend dispatch.",
                        metadata=metadata,
                    )
                )
            x = int(float(raw_x or 0))
            y = int(float(raw_y or 0))
            output_meta = params.get("__output_metadata") if isinstance(params.get("__output_metadata"), dict) else {}
            action_target = output_meta.get("action_target") if isinstance(output_meta, dict) else None
            if isinstance(action_target, dict):
                metadata["action_target_v1"] = dict(action_target)
                coordinate_space = str(action_target.get("coordinate_space", coordinate_space) or coordinate_space)
                source = str(action_target.get("source_kind", "action_target_v1") or "action_target_v1")
                recognition_node_id = str(action_target.get("source_node", "") or "")
                frame_id = action_target.get("frame_id") if isinstance(action_target.get("frame_id"), int) else None
                timestamp = str(action_target.get("created_at", "") or action_target.get("timestamp", "") or "")
            else:
                source = "action_target_v1"
                recognition_node_id = ""
                frame_id = None
                timestamp = ""
            return done(
                ActionTargetResult(
                    ok=True,
                    target_mode="action_target_v1",
                    coordinate_space=coordinate_space,
                    requested_xy={"x": x, "y": y},
                    resolved_xy={"x": x, "y": y},
                    source=source,
                    recognition_node_id=recognition_node_id,
                    frame_id=frame_id,
                    timestamp=timestamp,
                    warnings=warnings,
                    metadata=metadata,
                )
            )

        if target_mode not in self.RECOGNITION_TARGET_MODES:
            return done(
                ActionTargetResult(
                    ok=False,
                    target_mode=target_mode,
                    coordinate_space=coordinate_space,
                    error=f"未知 ActionTarget target_mode：{target_mode}",
                    metadata=metadata,
                )
            )

        node_id, rec = self._select_recognition_result(target_mode, params, recognition_results)
        if not rec:
            target_node = str(params.get("target_node", "") or "")
            msg = "没有可用的 RecognitionResult。"
            if target_mode.startswith("connected_target"):
                target_node = str(params.get("__target_binding_node", "") or "")
                msg = f"目标端口未连接到已执行的识别结果：{target_node or '<empty>'}"
            elif target_mode.startswith("recognition_node"):
                msg = f"找不到目标识别节点结果：{target_node or '<empty>'}"
            return done(
                ActionTargetResult(
                    ok=False,
                    target_mode=target_mode,
                    coordinate_space=coordinate_space,
                    recognition_node_id=target_node,
                    error=msg,
                    metadata={"available_recognition_nodes": list(recognition_results.keys())},
                )
            )

        rec_timestamp = str(rec.get("timestamp", "") or "")
        age_info = self._evaluate_recognition_age(rec_timestamp, params, warnings)
        metadata["age_guard"] = {
            "timestamp": rec_timestamp,
            "checked_at": age_info["checked_at"],
            "age_ms": age_info["age_ms"],
            "max_age_ms": age_info["max_age_ms"],
            "expired": age_info["expired"],
            "enabled": age_info["enabled"],
        }
        if age_info["expired"]:
            return done(
                ActionTargetResult(
                    ok=False,
                    target_mode=target_mode,
                    coordinate_space=str(rec.get("coordinate_space") or coordinate_space),
                    recognition_node_id=node_id,
                    frame_id=rec.get("frame_id"),
                    timestamp=rec_timestamp,
                    recognition_age_ms=age_info["age_ms"],
                    max_age_ms=age_info["max_age_ms"],
                    expired=True,
                    warnings=warnings,
                    error=(
                        f"识别结果已过期：{node_id} age={age_info['age_ms']:.1f}ms "
                        f"> max_age_ms={age_info['max_age_ms']:.1f}ms"
                    ),
                    metadata=metadata,
                )
            )

        if not bool(rec.get("matched", False)):
            return done(
                ActionTargetResult(
                    ok=False,
                    target_mode=target_mode,
                    coordinate_space=str(rec.get("coordinate_space") or coordinate_space),
                    recognition_node_id=node_id,
                    frame_id=rec.get("frame_id"),
                    timestamp=rec_timestamp,
                    recognition_age_ms=age_info["age_ms"],
                    max_age_ms=age_info["max_age_ms"],
                    expired=bool(age_info["expired"]),
                    error=f"目标识别结果未命中：{node_id}",
                    metadata={"recognition_kind": rec.get("kind"), "score": rec.get("score"), "age_guard": metadata.get("age_guard")},
                )
            )

        x, y, source = self._point_from_recognition(target_mode, rec)
        if x is None or y is None:
            return done(
                ActionTargetResult(
                    ok=False,
                    target_mode=target_mode,
                    coordinate_space=str(rec.get("coordinate_space") or coordinate_space),
                    recognition_node_id=node_id,
                    frame_id=rec.get("frame_id"),
                    timestamp=rec_timestamp,
                    recognition_age_ms=age_info["age_ms"],
                    max_age_ms=age_info["max_age_ms"],
                    expired=bool(age_info["expired"]),
                    error=f"RecognitionResult 没有可用点击点：{node_id}",
                    metadata={"recognition_kind": rec.get("kind"), "age_guard": metadata.get("age_guard")},
                )
            )

        coordinate_space = str(rec.get("coordinate_space") or coordinate_space)
        requested_xy = {"x": int(x), "y": int(y)}
        rx, ry = self._apply_offsets_and_random(params, int(x), int(y), warnings)
        metadata.update(
            {
                "recognition_kind": rec.get("kind"),
                "score": rec.get("score"),
                "threshold": rec.get("threshold"),
                "capture_final_backend": rec.get("capture_final_backend"),
                "occlusion_risk": rec.get("occlusion_risk"),
            }
        )
        return done(
            ActionTargetResult(
                ok=True,
                target_mode=target_mode,
                coordinate_space=coordinate_space,
                requested_xy=requested_xy,
                resolved_xy={"x": int(rx), "y": int(ry)},
                source=source,
                recognition_node_id=node_id,
                frame_id=rec.get("frame_id"),
                timestamp=rec_timestamp,
                recognition_age_ms=age_info["age_ms"],
                max_age_ms=age_info["max_age_ms"],
                expired=bool(age_info["expired"]),
                warnings=warnings,
                metadata=metadata,
            )
        )

    def _evaluate_recognition_age(self, timestamp_text: str, params: dict[str, Any], warnings: list[str]) -> dict[str, Any]:
        max_age_ms = float(params.get("max_age_ms", 1000) or 0)
        checked_at = datetime.now(timezone.utc)
        info: dict[str, Any] = {
            "enabled": max_age_ms > 0,
            "checked_at": checked_at.isoformat(timespec="milliseconds"),
            "age_ms": None,
            "max_age_ms": max_age_ms,
            "expired": False,
        }
        if max_age_ms <= 0:
            return info
        if not timestamp_text:
            warnings.append("识别结果缺少 timestamp，无法进行 max_age_ms 检查。")
            return info
        try:
            normalized = timestamp_text.replace("Z", "+00:00")
            captured_at = datetime.fromisoformat(normalized)
            if captured_at.tzinfo is None:
                captured_at = captured_at.replace(tzinfo=timezone.utc)
            age_ms = (checked_at - captured_at.astimezone(timezone.utc)).total_seconds() * 1000.0
            if age_ms < 0:
                warnings.append(f"识别结果 timestamp 位于未来：age={age_ms:.1f}ms，按 0ms 处理。")
                age_ms = 0.0
            info["age_ms"] = age_ms
            info["expired"] = bool(age_ms > max_age_ms)
            if info["expired"]:
                warnings.append(f"识别结果超过 max_age_ms：age={age_ms:.1f}ms > {max_age_ms:.1f}ms。")
        except Exception as exc:
            warnings.append(f"无法解析识别结果 timestamp={timestamp_text!r}：{exc}")
        return info

    def _select_recognition_result(
        self,
        target_mode: str,
        params: dict[str, Any],
        recognition_results: dict[str, dict[str, Any]],
    ) -> tuple[str, dict[str, Any] | None]:
        if target_mode == "last_recognition_center":
            for node_id in reversed(list(recognition_results.keys())):
                return node_id, recognition_results.get(node_id)
            return "", None
        if target_mode.startswith("connected_target"):
            target_node = str(params.get("__target_binding_node", "") or "")
            if not target_node:
                return "", None
            return target_node, recognition_results.get(target_node)
        target_node = str(params.get("target_node", "") or "")
        if not target_node:
            return "", None
        return target_node, recognition_results.get(target_node)

    def _point_from_recognition(self, target_mode: str, rec: dict[str, Any]) -> tuple[int | None, int | None, str]:
        if target_mode in {"last_recognition_center", "recognition_node_center", "connected_target_center"}:
            center = rec.get("center") if isinstance(rec.get("center"), dict) else None
            if center is not None and center.get("x") is not None and center.get("y") is not None:
                return int(center.get("x")), int(center.get("y")), "recognition.center"
        box = rec.get("box") if isinstance(rec.get("box"), dict) else None
        if box is not None:
            x = box.get("x")
            y = box.get("y")
            w = box.get("w")
            h = box.get("h")
            if x is not None and y is not None and w is not None and h is not None:
                return int(x) + int(w) // 2, int(y) + int(h) // 2, "recognition.box_center"
        # color point results do not have center/box.  Use first matched point as a useful v0 fallback.
        points = rec.get("points") if isinstance(rec.get("points"), list) else []
        for point in points:
            if isinstance(point, dict) and bool(point.get("matched", False)):
                x = point.get("x")
                y = point.get("y")
                if x is not None and y is not None:
                    return int(x), int(y), "recognition.first_matched_point"
        return None, None, ""

    def _apply_offsets_and_random(self, params: dict[str, Any], x: int, y: int, warnings: list[str]) -> tuple[int, int]:
        ox = int(params.get("offset_x", 0) or 0)
        oy = int(params.get("offset_y", 0) or 0)
        rx = int(x) + ox
        ry = int(y) + oy
        radius = int(params.get("random_radius", 0) or 0)
        if radius > 0:
            dx = random.randint(-radius, radius)
            dy = random.randint(-radius, radius)
            rx += dx
            ry += dy
            warnings.append(f"已应用随机半径 random_radius={radius}：dx={dx}, dy={dy}")
        return rx, ry
