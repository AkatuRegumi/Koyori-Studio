# Automation Studio — ModelResource Stack / Scene-specialized Observer Profile Plan

> ARCHIVE_REFERENCE / 非当前施工队列。既有功能先按源码复用，未立项方向不自动成为验收门。
> 当前工作仅由 [P0 执行台账](../planning/KOYORI_PENDING_CLOSURE_LEDGER.md) 排序；原架构/clean-room 约束保留。

> 文档性质：Future Planning / Non-Active Roadmap / Perception Architecture Memo  
> 建议放置位置：`docs/future/` 或 `docs/planning/`  
> 形成日期：2026-06-27（Asia/Tokyo）  
> 当前主线不变：本文不推进版本、不修改 APP_VERSION、不修改 Release Markers、不改变 Blueprint v2 / RuntimePlan / Runner v2 / DetectionBus 既有语义。  
> 关联规划：
> - `Automation_Studio_INTERACTIVE_TRAINING_WORKBENCH_AND_ASSET_ASSISTED_DATASET_PLAN.md`
> - `Automation_Studio_CAPTURE_BACKEND_V2_OBS_LIKE_GPU_CAPTURE_PLAN.md`
> - `Automation_Studio_FUTURE_PERCEPTION_BEHAVIOR_AI_BRIDGE_PLAN.md`
> - `Automation_Studio_GAME_LAYER_BEHAVIOR_ROADMAP_AND_CLEAN_ROOM_BOUNDARY.md`

---

## 0. 文档目的

本文记录一个后续重要方向：

```text
不要把所有视觉与行为压力压到一个“全能模型”上。
改为使用多个碎片化、专用化、高质量、可审计的模型 / Profile 组合，
通过 ModelResource Registry、ObserverProfile、DetectionBus、SceneState 与 BehaviorProfile 统一协调。
```

该思想可类比节点式创作系统中的“多个专用模块分别控制不同维度”：

```text
通用底座负责基础能力
专用模型负责某类稳定性
专用控制模块负责某类约束
最终由工作流统一组合
```

但在 Automation Studio 中，不能简单复制外部工具的协议、字段或实现方式。  
该方向必须转换成 Automation Studio 自己的概念：

```text
ModelResource
ObserverProfile
PerceptionProvider
DetectionEvent
DetectionBus
ModelFusion
SceneState
EncounterState
RoomProfile
BehaviorProfile
RouteProfile
BehaviorRuntime
InputOwnership
BehaviorTrace
```

---

## 1. 核心判断

该方向值得进入 Automation Studio 的长期规划。

主要原因：

```text
1. 单个全能 YOLO / 全能视觉模型压力过大。
2. 不同场景、房间、怪物、UI、危险区的视觉规律不同。
3. 小而专的模型更容易快速训练、快速修正、快速验证。
4. 多模型组合可以降低单点失败概率。
5. Training Workbench 可以支持快速产出这些模型。
6. ModelResource Registry 可以追踪每个模型的来源、用途、指标与失败案例。
7. Fixed Map Replay Benchmark 可以验证“任务级成功率”，而不是只看 mAP。
```

推荐最终形态：

```text
Global Perception Model
+ Scene-specialized Perception Models
+ UI / Prompt / Danger / Loot 专用模型
+ Tracker / State Classifier / RoomProfile
+ RouteProfile / BehaviorProfile
→ ModelFusion
→ SceneState
→ BehaviorRuntime
```

不推荐形态：

```text
一个超大模型直接看画面并直接决定按键
多个 YOLO 结果互相覆盖但没有融合规则
训练工具生成模型后自动替换运行模型
模型绕过 DetectionBus / SceneState 直接控制 Runner
```

---

## 2. 与现有规划的关系

### 2.1 与 Interactive Training Workbench 的关系

Training Workbench 负责生产数据与模型：

```text
Capture / Replay
→ 手动少量关键帧标注
→ Tracker / YOLO 预标注辅助
→ 本地贴图资源自动抠图
→ 合成训练数据
→ hard sample 错题回收
→ 周期性训练
→ ModelResource 版本化
→ Fixed Map Benchmark 验证
→ 人工批准后供 Observer 使用
```

本文提出的 ModelResource Stack 是 Training Workbench 的后续消费方式：

```text
Training Workbench
→ ModelResource Registry
→ ObserverProfile
→ ModelFusion
→ DetectionBus
→ SceneState
→ BehaviorRuntime
```

### 2.2 与 Capture Backend v2 的关系

Capture Backend v2 提供低延迟、可审计的帧事实源。

所有模型与 Observer 都应消费统一 FrameSnapshot / FrameHandle / FrameLease 语义：

```text
Capture Backend v2
→ FrameBus
→ PerceptionProvider / Observer
→ DetectionEvent
→ DetectionBus
```

禁止：

```text
每个模型自己截图
每个 Observer 自己抓屏
YOLO 自己绕过 FrameBus
OCR / Template / Color 各自拿不同时间点的画面
模型基于旧帧驱动行为
```

多模型组合的前提是：

```text
同一批 DetectionEvent 能被追溯到同一个 frame_id / timestamp / coordinate_space / backend_generation / device_generation。
```

### 2.3 与 Behavior Runtime 的关系

行为层不应直接吃模型输出。

正确链路：

```text
DetectionEvent[]
→ DetectionBus
→ ModelFusion / EvidenceResolver
→ SceneState
→ EncounterState / RoomProfile
→ BehaviorProfile / RouteProfile
→ BehaviorRuntime
→ InputOwnership
```

模型只负责“提供证据”。  
行为层负责“解释证据并选择动作”。  
InputOwnership 负责“安全执行与释放”。

---

## 3. 模型类型分类

本文建议不要把所有东西都叫 YOLO 模型。应区分以下类型。

### 3.1 Global Perception Model

用途：

```text
陌生或通用场景的基础识别
```

典型类别：

```text
player
enemy
elite_enemy
boss
loot
exit
danger_zone
interaction_target
prompt
ui_button
```

目标：

```text
泛化保底
进入陌生房间时不至于完全失明
为 SceneState 提供基础对象证据
```

特点：

```text
覆盖面广
精度不一定最强
阈值相对保守
适合与专用模型叠加
```

### 3.2 Scene / Room-specialized Perception Model

用途：

```text
某个副本、某个房间、某个 boss 阶段、某类固定地图的专用识别
```

示例：

```text
dungeon_a_room_03_enemy_detector
boss_phase_2_danger_detector
room_05_exit_detector
fixed_map_loot_detector
```

目标：

```text
降低该场景的漏检与误检
处理固定房间中的特殊怪物、机关、出口、遮挡、死亡残影
```

特点：

```text
训练样本少但针对性强
可由 Fixed Map Replay Benchmark 快速验证
只在对应 scene_scope / room_scope 生效
```

### 3.3 Role-specific Perception Model

用途：

```text
专门识别某类行为相关对象
```

示例：

```text
danger_zone_detector
loot_detector
ui_prompt_detector
exit_detector
interaction_target_detector
```

目标：

```text
把行为风险高的类别独立出来，提高召回率或降低误触率。
```

典型策略：

```text
danger_zone：宁可多报，也不要漏报
loot：宁可保守，也不要误把特效当掉落
exit：必须高稳定，不能误判传送门 / 背景装饰
ui_prompt：需要绑定窗口/坐标/文字证据
```

### 3.4 Tracker / Temporal Model

用途：

```text
跨帧维持同一对象身份
处理遮挡、残影、目标切换、短暂消失
```

目标：

```text
减少 target_switch
减少单帧抖动
支持 TargetLock
支持 BehaviorRuntime 的连续控制
```

它不一定是深度学习模型，也可以是：

```text
SORT / DeepSORT 类跟踪器
光流 / 模板局部追踪
bbox 运动预测
规则过滤器
```

### 3.5 Scene / Room State Classifier

用途：

```text
判断当前处于哪个房间、哪个阶段、哪个状态。
```

示例状态：

```text
room_01
room_02
boss_phase_1
boss_phase_2
loot_phase
transition_phase
death_or_retry_screen
inventory_open
```

目标：

```text
为 ObserverProfile 选择提供条件。
```

例如：

```text
当前 room_id = room_03
→ 启用 room_03_enemy_detector
→ 启用 room_03_route_profile
→ 禁用 boss_phase_detector
```

### 3.6 RouteProfile / BehaviorProfile

用途：

```text
记录某个房间或固定地图中的移动与行为策略。
```

这不是 YOLO。  
它不负责“看见什么”，而负责“如何走、如何打、如何拾取、如何退出”。

早期推荐形态：

```text
waypoint graph
walkable mask
danger mask
preferred route
fallback route
stuck recovery points
target priority rules
door / exit transition rules
```

后期可考虑：

```text
replay-derived route policy
imitation learning policy
small policy model
cost-map based route scorer
```

但无论何种形式，它都不能直接发送真实输入。

正确输出应是：

```text
RoutePlanCandidate
MoveIntentCandidate
TargetPriorityCandidate
RecoveryIntentCandidate
```

再由 BehaviorRuntime 和 InputOwnership 处理。

---

## 4. ModelResource 扩展建议

现有 Training Workbench 规划中的 ModelResource 可进一步扩展。

建议字段：

```text
ModelResource
  model_id
  display_name
  model_type
  model_path
  model_format
  class_map
  dataset_version
  training_job_id
  training_args
  metrics
  latency_profile
  intended_use
  known_failure_cases
  class_thresholds
  compatible_observer
  approval_status

  scope:
    game_id
    project_id
    dungeon_id
    room_id
    phase_id
    ui_state
    scene_state
    coordinate_space

  model_role:
    global_perception
    room_perception
    role_specific_perception
    ui_prompt_detector
    danger_detector
    loot_detector
    tracker
    scene_classifier
    route_profile
    behavior_profile

  runtime_policy:
    default_enabled
    requires_manual_approval
    max_frame_age_ms
    compatible_capture_backend
    fallback_model_id
    mutually_exclusive_with
    priority
    fusion_policy_id
```

注意：

```text
ModelResource 是资源记录，不是运行时命令。
它不能包含真实输入权限。
它不能直接决定 Runner 路由。
它不能自动替换正在运行的模型。
```

---

## 5. ObserverProfile 设计建议

ObserverProfile 用于描述一组模型如何在某个场景下共同工作。

示例：

```text
ObserverProfile
  profile_id: dungeon_a_room_03_profile
  scope:
    dungeon_id: dungeon_a
    room_id: room_03

  frame_source:
    required_coordinate_space: window_content
    max_frame_age_ms: 80

  observers:
    - observer_id: global_object_detector
      model_id: global_yolo_v3
      role: global_perception
      enabled: true
      priority: 10

    - observer_id: room_enemy_detector
      model_id: dungeon_a_room_03_enemy_yolo_v1
      role: room_perception
      enabled: true
      priority: 30

    - observer_id: danger_zone_detector
      model_id: dungeon_a_danger_zone_yolo_v2
      role: danger_detector
      enabled: true
      priority: 40

    - observer_id: loot_detector
      model_id: dungeon_a_loot_yolo_v1
      role: loot_detector
      enabled: true
      priority: 20

  fusion_policy:
    policy_id: room_03_detection_fusion_v1
    room_model_overrides_global_for_enemy: true
    danger_detector_high_recall_mode: true
    loot_detector_requires_temporal_confirmation: true
```

ObserverProfile 的价值：

```text
1. 不需要每次蓝图手工拼很多模型。
2. 可以按房间 / 场景 / 阶段自动启用合适模型。
3. 方便 benchmark 对比不同模型组合。
4. 方便失败复盘：知道是哪一个模型或融合策略影响了结果。
```

---

## 6. ModelFusion / EvidenceResolver 设计建议

多个模型会产生冲突。必须有融合层，不允许结果散落到行为层。

### 6.1 输入

```text
DetectionEvent[]
  event_id
  frame_id
  timestamp
  model_id
  observer_id
  model_role
  scope
  class_name
  confidence
  bbox
  mask optional
  coordinate_space
  source_generation
```

### 6.2 输出

```text
ResolvedEvidence[]
  evidence_id
  frame_id
  class_name
  resolved_bbox
  source_events
  confidence
  resolution_reason
  freshness
  conflict_status
```

### 6.3 常见融合规则

```text
room-specific model overrides global model for scoped classes
danger detector can add danger evidence even if global model missed it
loot detector requires temporal stability before collect intent
ui_prompt detector must match UI state / OCR / template evidence
exit detector requires scene transition context or repeated confirmation
low-confidence detections enter candidate state, not committed state
old frame / generation mismatch detections rejected
```

### 6.4 冲突处理

冲突类型：

```text
same_object_multi_model_overlap
class_disagreement
room_scope_mismatch
stale_frame
low_confidence
temporal_instability
model_role_conflict
```

输出行为：

```text
accept
reject
downgrade_to_candidate
require_temporal_confirmation
require_manual_review_in_training_workbench
```

---

## 7. 与 SceneState 的关系

SceneState 应消费融合后的证据，而不是直接消费某个模型原始输出。

推荐链路：

```text
DetectionEvent
→ ModelFusion
→ ResolvedEvidence
→ SceneStateBuilder
→ SceneState
```

SceneState 内部可包含：

```text
SceneState
  frame_id
  timestamp
  scene_id
  room_id
  phase_id
  player_state
  enemies
  bosses
  loot
  exits
  danger_zones
  interaction_targets
  ui_prompts
  confidence_summary
  freshness_summary
  model_stack_summary
```

`model_stack_summary` 用于复盘：

```text
global model used: true
room model used: true
danger model used: true
tracker used: true
fusion conflicts: 2
stale events rejected: 1
```

---

## 8. 与 BehaviorProfile / RouteProfile 的关系

BehaviorProfile 不应硬编码到 YOLO 类别里。

正确方式：

```text
SceneState 提供当前局面
BehaviorProfile 决定目标优先级
RouteProfile 提供移动候选
BehaviorRuntime 选择行为
MotionController / CombatController 执行
InputOwnership 管理真实输入
```

示例：

```text
BehaviorProfile dungeon_a_room_03:
  if danger_zone near player:
    priority = dodge / stop / wait
  elif enemy alive:
    priority = combat
  elif loot stable:
    priority = collect
  elif exit visible:
    priority = move_to_exit
  else:
    priority = recovery_scan
```

RouteProfile 示例：

```text
RoomRouteProfile room_03:
  waypoints:
    spawn
    safe_left
    enemy_cluster_center
    loot_area
    exit_gate
  danger_masks:
    boss_laser_zone
    floor_trap_zone
  fallback:
    stuck_recovery_left_right
    return_to_spawn_anchor
```

早期不要直接训练黑盒路线模型。  
优先使用：

```text
规则 + waypoint graph + fixed map replay correction + hard sample recovery
```

后期再考虑：

```text
imitation learning
route scoring model
policy distillation
```

---

## 9. 训练与验证飞轮

### 9.1 生产模型

```text
Capture / Replay
→ AnnotationProject
→ DatasetVersion
→ TrainingJob
→ ModelResource
→ Benchmark
→ approval_status = approved
```

### 9.2 场景专用模型生产方式

```text
1. 固定地图录制 replay。
2. 对少量关键帧标注敌人 / 危险区 / 出口 / 掉落物。
3. 用 Tracker 传播 bbox。
4. 用 YOLO Pre-labeling 修正错题。
5. 用本地贴图资源合成稀有姿态。
6. 导出 room-specific dataset。
7. 训练 room-specific ModelResource。
8. 在 Fixed Map Replay Benchmark 中对比：
   - global only
   - global + room model
   - global + room + danger
   - global + room + danger + tracker
```

### 9.3 任务级指标

不要只看 mAP。必须看任务级指标：

```text
MoveTo success rate
Combat target acquisition success
Collect success
Exit transition success
Danger avoidance recall
Target switch count
False positive count
False negative count
Frame age at decision
Manual corrections count
Stuck recovery count
Input abort count
```

判定原则：

```text
如果模型 mAP 上升，但 MoveTo / Combat / Collect / Exit 任务级成功率下降，应判定为不通过。
```

---

## 10. 最小可行切片

### M0 — Planning Only

```text
只加入本文档。
不改源码。
不推进版本。
不改变 Runner / RuntimePlan / DetectionBus 语义。
```

### M1 — ModelResource Metadata Extension

目标：

```text
扩展 ModelResource schema，支持 model_role / scope / intended_use / approval_status / class_thresholds。
```

验收：

```text
能注册 global model 与 room model。
能 dump ModelResource registry。
不接 Runner。
不接真实输入。
```

### M2 — ObserverProfile JSON Schema

目标：

```text
定义 ObserverProfile，允许一个场景引用多个 ModelResource。
```

验收：

```text
能 validate observer_profile。
能解析 profile 中的 model_id。
能检查 scope 与 role。
不运行模型。
```

### M3 — Replay-only ModelFusion Dry-run

目标：

```text
在 replay / fake DetectionEvent 上测试多模型融合。
```

验收：

```text
输入 global + room + danger 假事件。
输出 ResolvedEvidence。
能记录冲突与 rejection reason。
不消费真实画面。
不接行为层。
```

### M4 — Fixed Map Benchmark for Model Stack

目标：

```text
对比不同 ModelResource Stack 的 replay 表现。
```

验收：

```text
global only vs global+room vs global+room+danger
输出 false_positive / false_negative / target_switch / danger_missed 等指标。
```

### M5 — Training Workbench Integration

目标：

```text
Training Workbench 可将训练产物登记为带 scope 的 ModelResource。
```

验收：

```text
训练结果不会自动替换运行模型。
必须 manual approval。
```

### M6 — SceneState Builder Integration

目标：

```text
SceneState 从 ResolvedEvidence 构建，而不是直接吃 raw DetectionEvent。
```

验收：

```text
SceneState 含 model_stack_summary。
过期 frame / generation mismatch 被拒绝。
```

### M7 — BehaviorProfile / RouteProfile Dry-run

目标：

```text
让场景专用 Profile 影响行为候选，但不真实输入。
```

验收：

```text
输入 replay SceneState。
输出 MoveIntentCandidate / CombatIntentCandidate / CollectIntentCandidate。
不调用 InputService。
```

---

## 11. 安全与边界

必须坚持：

```text
default off
manual approval before runtime use
no automatic model replacement
no direct Runner control
no direct real input
no continuous input loop
no hidden behavior change
no per-frame JSON sidecar read in hotpath
no model consuming window permission directly
no Training Workbench → Runner shortcut
```

模型失效时：

```text
SceneState freshness 过期
→ BehaviorRuntime 停止或降级
→ InputOwnership release / emergency release
→ 写入 BehaviorTrace / failure reason
```

模型冲突时：

```text
不要让多个模型各自触发动作。
必须先进入 ModelFusion / EvidenceResolver。
```

---

## 12. Clean-room 边界

允许：

```text
借鉴节点式工作流的“多模块组合”思想。
借鉴通用 CV / YOLO / tracker / ensemble / benchmark 思想。
使用官方 YOLO / OCR / ONNX / CUDA / DirectML 文档。
```

禁止：

```text
复制 ComfyUI 节点协议 / schema / node package 结构。
把 ComfyUI 模型字段或工作流字段引入 Automation Studio 核心协议。
复制 Maa / ok-script / OBS / ComfyUI 代码、schema、字段名、示例工程。
把外部项目兼容模式作为目标。
```

正确表达：

```text
Implement Automation Studio ModelResource Stack.
Implement Automation Studio ObserverProfile.
Implement Automation Studio ModelFusion.
Implement Automation Studio SceneState integration.
```

不要表达为：

```text
Make it like ComfyUI model stack.
Support ComfyUI workflow.
Import external node graph.
```

---

## 13. 不应现在做的事

```text
不要打断 V4.37.x 当前真实输入门控主线。
不要在 V4.37.33 前塞入该计划的实现。
不要把路线模型直接做成真实输入控制器。
不要把 Training Workbench 接到普通 Runner。
不要自动替换当前运行模型。
不要把所有类别按怪物素材名细分到不可维护。
不要一开始训练黑盒最优路线模型。
不要绕过 DetectionBus / SceneState。
不要让多个模型直接争夺 InputOwnership。
```

---

## 14. 推荐实施位置

建议作为 future planning 文档加入：

```text
docs/future/Automation_Studio_MODEL_RESOURCE_STACK_AND_SCENE_SPECIALIZED_OBSERVER_PROFILE_PLAN.md
```

或：

```text
docs/planning/Automation_Studio_MODEL_RESOURCE_STACK_AND_SCENE_SPECIALIZED_OBSERVER_PROFILE_PLAN.md
```

如果后续进入实现阶段，建议新增内部模块方向：

```text
automation_studio/
  model_resources/
    models.py
    registry.py
    validator.py

  observer_profiles/
    models.py
    resolver.py
    validator.py

  perception_fusion/
    models.py
    resolver.py
    diagnostics.py

  behavior_profiles/
    models.py
    route_profile.py
    validator.py
```

但这些目录只是未来建议，不应在当前讨论文档阶段创建。

---

## 15. 最终备忘结论

```text
该方向值得保留并进入后续规划。

核心不是“训练一个万能模型”，
而是：

多个小而专的 ModelResource
→ 由 ObserverProfile 按场景启用
→ 由 ModelFusion 统一冲突解决
→ 由 DetectionBus / SceneState 保持可审计证据链
→ 由 BehaviorProfile / RouteProfile 决定行为候选
→ 由 BehaviorRuntime / InputOwnership 安全执行。

这条路线可以大幅降低单模型压力，
让模型迭代更快、失败复盘更清楚、场景专精更可控。

轻量 YOLO 训练工具负责快速生产这些碎片化高质量模型；
Fixed Map Replay Benchmark 负责判断它们是否真的提升任务级成功率；
人工批准后的 ModelResource 才能供 Observer 使用。
```
