# Automation Studio — Interactive Training Workbench / Asset-assisted Dataset Plan

> ARCHIVE_REFERENCE / 非当前施工队列。既有功能先按源码复用，未立项方向不自动成为验收门。
> 当前工作仅由 [P0 执行台账](../planning/KOYORI_PENDING_CLOSURE_LEDGER.md) 排序；原架构/clean-room 约束保留。

> 文档性质：Future Planning / Non-Active Roadmap / Training Architecture Memo  
> 建议放置位置：`docs/future/` 或 `docs/planning/`  
> 形成日期：2026-06-18（Asia/Tokyo）  
> 当前主线不变：本文不推进版本、不修改 APP_VERSION、不修改 Release Markers、不改变 Blueprint v2 / RuntimePlan / Runner v2 / DetectionBus 既有语义。  
> 关联规划：`Automation_Studio_CAPTURE_BACKEND_V2_OBS_LIKE_GPU_CAPTURE_PLAN.md`  
> 目的：记录“交互式训练工作台 / 边玩边标注 / 追踪辅助自动标注 / 本地贴图资源辅助生成数据集 / active learning 错题回收 / 模型资源化”的后续方向。

---

## 0. 核心判断

该方向可以部署到 Automation Studio 中，但不应作为当前 Runner 或真实输入链路的一部分。

推荐定位：

```text
Automation Studio Interactive Training Workbench
= 数据采集
+ 标注修正
+ 追踪辅助标注
+ 本地贴图资源导入
+ 合成训练数据生成
+ YOLO 训练调度
+ 模型资源管理
+ dry-run / replay 验证
```

它不直接控制游戏，也不直接改变行为层。

正确关系：

```text
Capture Backend v2
→ Frame / Replay / Dataset
→ Training Workbench
→ Model Resource
→ YOLO Observer / Perception Provider
→ DetectionBus
→ SceneState
→ BehaviorRuntime
```

错误关系：

```text
Training Workbench
→ 直接真实输入
→ 直接控制 Runner
→ 运行时偷偷改模型
→ 无审计地替换行为用模型
```

---

## 1. 是否能部署到现有软件

结论：

```text
能部署，而且非常适合 Automation Studio。
```

但必须分阶段部署。

### 1.1 适合部署的原因

Automation Studio 已经具备或正在形成：

```text
Blueprint v2
NodeSpec / PortSpec / ParamSpec
RuntimePlan
Runner v2
DetectionBus
SceneState
BehaviorTrace
OCR / YOLO Runtime
受控真实输入与 pre-live 审计链
```

这些能力天然需要更高质量的视觉数据与模型资源。

训练工作台可以补上：

```text
训练数据生产
模型迭代
失败样本回收
模型与行为配置的版本化
任务级模型验证
```

### 1.2 不应立刻做的集成

当前不建议：

```text
直接接普通 Runner
直接让模型训练结果自动替换正在运行的模型
直接接真实输入闭环
直接做无人值守自动学习
直接从第三方商业游戏中解包加密资源
```

先作为旁路工具：

```text
只读画面
只保存数据
只导出模型
只做 dry-run/replay 验证
```

---

## 2. 总体架构

```text
Interactive Training Workbench
  ├─ Capture / Replay Source
  ├─ Live Annotation Overlay
  ├─ Track-assisted Annotation
  ├─ Asset Importer
  ├─ Alpha / Chroma Key Extractor
  ├─ Synthetic Dataset Composer
  ├─ Hard Sample Queue
  ├─ Dataset Builder
  ├─ Training Runner
  ├─ Validation / Replay Benchmark
  └─ Model Registry
```

与主系统关系：

```text
CaptureBackend
  → FrameSnapshot / ReplayFrame

Training Workbench
  → AnnotationTrack
  → DatasetVersion
  → TrainingJob
  → ModelResource

Runtime
  → YOLO Observer uses approved ModelResource
  → DetectionBus consumes DetectionEvent
```

---

## 3. 推荐模块

### 3.1 Live Capture / Replay Source

输入来源：

```text
Capture Backend v2
现有 mss / bound_mss fallback
录制好的 replay frames
失败样本包
静态截图文件夹
```

职责：

```text
提供 frame_id
提供 timestamp
提供 coordinate_space
提供窗口 / 区域元数据
支持暂停 / 逐帧 / 回放速度控制
```

### 3.2 Live Annotation Overlay

目标：

```text
用户边玩边框选
或在录制回放中框选
```

操作方式：

```text
快捷键选择类别
鼠标拖框
删除误框
补漏框
确认 / 拒绝自动框
逐帧修正
```

建议快捷键：

```text
1 enemy
2 boss
3 player
4 loot
5 exit
6 danger_zone
Space 暂停 / 继续
A / D 前后逐帧
Delete 删除当前框
R 重新框选
E 确认当前 track
Q 标记错误
```

### 3.3 Track-assisted Annotation

目标：

```text
用户框一次
系统自动沿视频传播 bbox
用户只修正漂移 / 丢失 / 误追踪
```

核心对象：

```text
AnnotationTrack
  track_id
  class_name
  source
  keyframes
  propagated_frames
  confidence
  review_status
  start_frame
  end_frame
```

来源：

```text
manual_keyframe
tracker_propagated
model_prelabeled
asset_synthetic
review_corrected
```

追踪策略：

```text
高置信度自动通过
中置信度进入待审
低置信度停止传播
异常跳变要求人工确认
目标消失时结束 track
```

异常检测：

```text
bbox 面积突变
中心点跳变
置信度骤降
同类目标重叠
目标出屏
死亡 / 消失 / 残影
遮挡时间过长
```

### 3.4 YOLO Pre-labeling

第一版模型训练完成后，进入预标注模式：

```text
YOLO 先自动框
Tracker 保持同一对象 ID
用户只修误框 / 漏框 / 漂移
```

这会把工作量从：

```text
每张图都框
```

降低为：

```text
只处理错题
```

### 3.5 Asset Importer

目标：

```text
导入用户提供的本地贴图资源
提取 sprite / animation frame / mask / bbox
用于生成合成训练数据
```

支持对象：

```text
png / webp / bmp / tga 等常规图片
透明 PNG / RGBA
黑底 / 白底 / 特定透明色贴图
sprite sheet
atlas metadata
用户手动指定的图片序列
```

不做：

```text
不解包加密资源
不绕过 DRM
不内置第三方商业游戏资源
不分发导入素材
```

### 3.6 Alpha / Chroma Key Extractor

透明 PNG：

```text
读取 alpha channel
alpha > threshold 视为有效像素
计算 mask
计算 bbox
```

黑底 / 白底 / color key：

```text
用户选择 key color
设置 tolerance
生成 mask
预览去底效果
手动确认
```

注意：

```text
黑色可能是描边
白色可能是高光
不能默认无脑删除所有黑 / 白
```

需要工具提供：

```text
mask preview
bbox preview
膨胀 / 收缩
去噪
连通域过滤
手动修正
```

### 3.7 Synthetic Dataset Composer

目标：

```text
把本地贴图资源贴回真实背景
自动生成 YOLO bbox / mask label
```

输入：

```text
sprite frames
mask / bbox
真实背景截图
无怪地图背景
UI 遮挡样本
特效 hard negative
```

随机化：

```text
位置
缩放
左右翻转
透明度
轻微亮度 / 对比度
运动模糊
受击闪白
死亡残影
半出屏
多个怪重叠
UI 遮挡
技能特效遮挡
压缩噪声
```

输出：

```text
synthetic image
bbox label
mask label（可选）
source asset id
composition recipe
```

### 3.8 Hard Sample Queue

错误样本队列：

```text
false_positive
false_negative
target_switch
track_drift
occlusion
low_confidence
action_failed
collect_failed
exit_misjudged
danger_missed
```

每个样本应包含：

```text
frame image
frame_id / timestamp
model version
detections
manual corrections
SceneState snapshot（如果有）
BehaviorTrace（如果来自运行失败）
failure reason
review status
```

### 3.9 Dataset Builder

把中间数据导出为训练集。

推荐中间格式不要直接锁死 YOLO txt，而是：

```text
AnnotationProject
  frames/
  tracks/
  corrections/
  assets/
  synthetic_recipes/
  splits/
  metadata.json
```

导出格式：

```text
YOLO detect
YOLO segment（后续）
COCO（后续）
CVAT export（后续）
Automation Studio replay dataset
```

YOLO detect 输出：

```text
dataset/
  images/
    train/
    val/
    test/
  labels/
    train/
    val/
    test/
  data.yaml
```

### 3.10 Training Runner

职责：

```text
调用 Ultralytics / 后续训练后端
管理训练参数
记录训练日志
输出 best.pt / last.pt
生成 metrics
生成 latency benchmark
```

训练任务对象：

```text
TrainingJob
  job_id
  dataset_version
  base_model
  class_names
  image_size
  epochs
  batch
  device
  augment_profile
  output_dir
  status
  metrics
```

### 3.11 Model Registry

模型不能只是一个 `best.pt`。

推荐：

```text
ModelResource
  model_id
  model_path
  model_type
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
```

适配场景：

```text
combat_yolo
loot_yolo
ui_prompt_detector
danger_detector
```

---

## 4. 类别设计原则

不要按怪物素材名建类别。

不推荐：

```text
slime_idle_01
slime_attack_02
goblin_walk_03
skeleton_die_04
```

推荐：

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
```

原因：

```text
行为层关心的是可攻击、可拾取、可交互、危险、出口，而不是美术资源编号。
```

细节可以交给：

```text
SceneState
EncounterState
BehaviorProfile
class-specific thresholds
```

---

## 5. 数据来源组合

推荐比例随阶段变化。

### 5.1 早期

```text
合成数据 60%～80%
真实截图 20%～40%
```

目标：

```text
快速得到第一版可用模型
覆盖常见姿态 / 动作 / 缩放
减少纯手工标注
```

### 5.2 中期

```text
真实截图 50%～70%
合成数据 30%～50%
```

目标：

```text
用真实画面纠正 domain gap
用合成数据补稀有姿态和边界条件
```

### 5.3 后期

```text
真实失败样本主导
合成数据补边界
```

目标：

```text
降低误检
降低漏检
降低 target switch
稳定行为闭环
```

---

## 6. 固定地图重复刷图验证

用户设想的“第一遍模型学完后重复刷同一个图，直到完全了解”应作为正式 benchmark。

推荐名称：

```text
Fixed Map Replay Benchmark
```

流程：

```text
选择固定地图 / 固定关卡
运行模型叠框
记录全部 detections
用户修正误框 / 漏框
重新训练
再跑同一地图
对比改进
```

指标：

```text
false_positive_count
false_negative_count
target_switch_count
track_drift_count
death_afterimage_fp_count
loot_fp_count
exit_fp_count
danger_fn_count
average_frame_age_ms
inference_latency_ms
manual_corrections_count
```

通过标准示例：

```text
连续 N 次 replay
enemy false negative = 0
critical false positive = 0
target switch <= threshold
danger_zone recall >= threshold
```

---

## 7. 与 Behavior Runtime 的关系

训练工作台输出模型，但不直接控制行为。

部署链路：

```text
ModelResource approved
→ YOLO Observer config
→ DetectionEvent
→ DetectionBus
→ SceneState
→ TargetLock
→ BehaviorRuntime
```

模型验证必须包含任务级指标：

```text
MoveTo success
Combat success
Collect success
Exit transition success
danger avoidance success
stale state rejection
```

如果模型 mAP 变高，但任务级成功率下降，应判定为不通过。

---

## 8. UI 形态建议

### 8.1 主界面

```text
左侧：类别 / 工具 / 资源
中央：实时画面或回放画面
右侧：Tracks / Detections / Model Suggestions
底部：时间轴 / hard sample queue / 训练任务
```

### 8.2 时间轴颜色

```text
绿色：自动标注可信
黄色：需要确认
红色：追踪丢失 / 错误
蓝色：人工关键帧
紫色：模型预标注
橙色：hard sample
```

### 8.3 操作模式

```text
Live Label Mode
Replay Review Mode
Asset Import Mode
Synthetic Compose Mode
Train Mode
Benchmark Mode
Model Registry Mode
```

---

## 9. 安全与边界

必须默认关闭，不接真实输入。

要求：

```text
default off
data-only
no real input
no live dispatch
no ordinary Runner integration initially
manual approval before model promotion
model replacement requires explicit user action
dataset export does not include private window metadata unless allowed
```

商业游戏资源边界：

```text
允许用户导入自己选择的图片资源
不提供解包 / 破解 / DRM 绕过
不内置第三方商业游戏资源
不上传素材到外部服务
不自动分发训练集
```

隐私边界：

```text
截图可能包含私人信息
默认本地保存
导出前可清理窗口标题 / 路径 / PID
```

---

## 10. 推荐实施路线

### T0 — Planning Only

```text
只写规划文档
不改源码
不推进版本
不接主线
```

### T1 — Dataset Project Format

```text
定义 AnnotationProject / AnnotationTrack / DatasetVersion / ModelResource JSON schema
支持从图片文件夹导入
支持手工框选保存
支持导出 YOLO detect dataset
```

### T2 — Replay Review Workbench

```text
读取录制帧
逐帧显示
手动 bbox
删除 / 修正 / 类别切换
时间轴
导出 dataset
```

### T3 — Live Capture Label Mode

```text
接现有截图源或 Capture Backend v2
实时显示
暂停后标注
保存关键帧
不做真实输入
```

### T4 — Track-assisted Annotation

```text
接入 tracker
手动关键帧传播到后续帧
异常置信度进入待审
支持 track 修正
```

### T5 — YOLO Pre-labeling

```text
加载已有 ModelResource
自动预框
用户修正
修正进入 hard sample queue
```

### T6 — Asset Importer

```text
导入透明 PNG / 黑底白底贴图
alpha / chroma key mask
自动 bbox
sprite sheet 简单切分
```

### T7 — Synthetic Dataset Composer

```text
背景池
贴图随机合成
自动 label
hard negative 生成
dataset split
```

### T8 — Training Runner

```text
调用训练后端
记录训练 job
导入 best.pt
生成 ModelResource
```

### T9 — Fixed Map Replay Benchmark

```text
固定地图回放验证
统计误检 / 漏检 / 目标切换
模型版本对比
```

### T10 — Runtime Observer Integration

```text
经人工批准的 ModelResource 才能供 YOLO Observer 使用
保持默认关闭
不自动替换运行模型
```

---

## 11. 初期最小可行版本

最小 MVP 不需要一次做完全部。

建议最小切片：

```text
Replay Review Workbench
+ 手动框选
+ YOLO dataset export
+ Hard Sample Queue
```

然后第二步：

```text
YOLO Pre-labeling
+ 用户修正
```

第三步：

```text
Asset Importer
+ Synthetic Composer
```

第四步：

```text
Tracker 自动传播
```

理由：

```text
先解决“手动整理图片和 label 太麻烦”
再解决“每帧框太累”
再解决“贴图资源覆盖面”
最后再做追踪自动传播
```

---

## 12. 当前不建议做

```text
不做实时在线训练
不做无人监督自动标注全通过
不让 YOLO 边运行边自动替换权重
不直接解析第三方加密资源包
不把模型训练塞进 Runner 热路径
不把训练工具变成游戏 bot 执行器
不追求第一版支持所有游戏
```

---

## 13. 推荐文件名

建议后续加入项目：

```text
docs/future/Automation_Studio_INTERACTIVE_TRAINING_WORKBENCH_AND_ASSET_ASSISTED_DATASET_PLAN.md
```

或：

```text
docs/planning/Automation_Studio_INTERACTIVE_TRAINING_WORKBENCH_AND_ASSET_ASSISTED_DATASET_PLAN.md
```

---

## 14. 最终备忘结论

```text
该方向可以部署到 Automation Studio，
但应作为数据与模型资源生产工作台旁路落地。

最有价值的路线不是“纯手工标注 YOLO”，
而是：

Capture / Replay
→ 手动少量关键帧标注
→ Tracker / YOLO 预标注辅助
→ 本地贴图资源自动抠图
→ 合成训练数据
→ hard sample 错题回收
→ 周期性训练
→ ModelResource 版本化
→ Fixed Map Benchmark 验证
→ 人工批准后供 YOLO Observer 使用。

Capture Backend v2 解决高效拿画面，
Interactive Training Workbench 解决高效产数据，
Model Registry 解决模型可追踪部署。
```
