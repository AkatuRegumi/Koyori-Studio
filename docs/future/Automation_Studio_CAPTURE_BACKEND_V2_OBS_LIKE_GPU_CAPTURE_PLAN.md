# Automation Studio — Capture Backend v2 / OBS-like GPU Capture Host 规划备忘

> ARCHIVE_REFERENCE / 非当前施工队列。既有功能先按源码复用，未立项方向不自动成为验收门。
> 当前工作仅由 [P0 执行台账](../planning/KOYORI_PENDING_CLOSURE_LEDGER.md) 排序；原架构/clean-room 约束保留。

> 文档性质：Future Planning / Non-Active Roadmap / Capture Architecture Memo  
> 建议放置位置：`docs/future/` 或 `docs/planning/`  
> 形成日期：2026-06-18（Asia/Tokyo）  
> 更新日期：2026-06-18（Asia/Tokyo）  
> 当前主线不变：本文不推进版本、不修改 APP_VERSION、不修改 Release Markers、不改变 Blueprint v2 / RuntimePlan / Runner v2 / DetectionBus 既有语义。  
> 本次更新重点：在原 Capture Backend v2 / OBS-like GPU Capture Host 规划中补入 GPU resource lifetime、FrameLease、DeviceLost、显式同步、GPU 预处理队列、TDR 风险与 fail-closed 契约。

---

## 0. 背景判断

当前 Automation Studio 已经具备：

```text
Blueprint v2
NodeSpec / PortSpec / ParamSpec
RuntimePlan
Runner v2
DetectionBus
SceneState / Behavior Runtime 方向
OCR / YOLO Runtime
受控真实输入与 pre-live 审计链
```

后续如果要让实时行为控制继续推进，画面获取链路会成为核心瓶颈。

如果 Python / MSS 全屏截图链路在真实环境中达到约 250ms 级别，那么它已经不再是“截图模块慢一点”，而是会直接拖垮 MoveTo、dodge、attack、collect 等闭环控制。

典型问题：

```text
看到的是 250ms 前的位置
→ 行为控制器基于旧状态决策
→ 输入又产生额外延迟
→ 下一次观察仍然滞后
→ 控制器出现过冲、发飘、目标切换错误、旧坐标误点
```

因此后续必须把画面获取从“Python 桌面截图”升级为“原生 / GPU 级捕获事实源”。

---

## 1. 核心结论

推荐建立：

```text
Capture Backend v2 / OBS-like GPU Capture Host
```

它不是 OBS clone，也不是直接依赖 OBS，而是学习 OBS 的正确捕获思想：

```text
尽量从 GPU / 图形 API 层拿帧
避免 CPU 桌面截图
避免 PNG/JPEG 编码
避免 Python 搬全屏大图
避免每个 Observer 各自截图
尽量只把结构化 DetectionEvent 回传给 Python 行为层
```

但 Capture Backend v2 不能只被定义成“更快截图”。

它必须同时是：

```text
GPU resource lifecycle 管理器
FrameLease / FrameHandle 生命周期管理器
DeviceLost / DeviceReset fail-closed 管理器
显式 GPU 同步管理器
FrameBus / DetectionBus 的帧事实源
```

一句话目标：

```text
让 Automation Studio 从“截图后识别”升级为
“低延迟帧事实源 → 可审计 FrameLease → 感知事件 → SceneState → 行为控制”。
```

---

## 2. 为什么参考 OBS-like，而不是直接使用 OBS

OBS 的 Game Capture / Display Capture / Window Capture 证明了低延迟捕获路线是可行的。它的优势来自：

```text
GPU 捕获
shared texture
低拷贝路径
GPU 合成 / 编码
成熟的 source 管理思想
```

但 Automation Studio 不建议直接依赖 OBS 本体作为核心捕获后端，原因：

```text
1. OBS 主要面向直播 / 录制 / 合成 / 编码，不是自动化控制证据链。
2. Automation Studio 需要 frame_id / timestamp / coordinate_space / window_identity / evidence freshness / action verification。
3. OBS 作为外部依赖过重，会引入 scene/source/filter/virtual camera/plugin 配置复杂度。
4. 如果深度链接 libobs 或写强耦合插件，后续闭源分发、版权登记、许可证治理会变复杂。
5. OBS 输出的是视频帧；Automation Studio 需要的是可审计、可追踪、可拒绝旧帧的控制证据帧。
```

正确策略：

```text
学习 OBS 的捕获思想
不要复制 OBS 代码 / schema / 插件结构
不要让 OBS 成为核心依赖
建立 Automation Studio 自己的轻量 GPU Capture Host
```

---

## 3. 推荐总体架构

```text
AutomationCaptureHost.exe / capture_host.dll
  ├─ CaptureBackend: mss_fallback
  ├─ CaptureBackend: wgc_d3d11
  ├─ CaptureBackend: dxgi_output_duplication
  ├─ CaptureBackend: dxgi_duplicate_output1
  ├─ optional experimental backend: game-capture-like for toy/self-owned windows only
  ├─ ROI crop
  ├─ resize / color convert
  ├─ latest-only frame ring buffer
  ├─ FrameLease / FrameHandle lifecycle
  ├─ DeviceLost / DeviceReset fail-closed handling
  ├─ shared memory / shared texture / IPC
  └─ capture profiler

Automation Studio Python
  ├─ FrameBus client
  ├─ Perception Providers
  ├─ DetectionBus
  ├─ SceneState
  ├─ TargetLock
  ├─ BehaviorRuntime
  └─ InputOwnership
```

基本链路：

```text
GPU / Window / Output
→ Native Capture Host
→ FrameSnapshot / FrameHandle / FrameLease
→ Perception Provider
→ DetectionEvent
→ DetectionBus
→ SceneState
→ BehaviorRuntime
```

禁止链路：

```text
每个识别节点各自截图
→ PIL/QImage/QPixmap/PNG 多次转换
→ Python 搬全屏图
→ YOLO 前再上传 GPU
→ 行为层消费旧帧
```

---

## 4. CaptureBackend 候选路线

### 4.1 MSS fallback

用途：

```text
低频调试
失败复盘
兼容环境
无 GPU capture 可用时 fallback
```

不适合：

```text
实时 MoveTo
高频战斗闭环
dodge / danger zone
长时间持续感知
```

### 4.2 Windows Graphics Capture / WGC

定位：

```text
现代 Windows 官方窗口 / 显示器捕获路线
适合做主力 window capture backend 候选
```

优点：

```text
支持窗口捕获
能拿到 Direct3D surface
与现代 Windows 图形栈更匹配
比 Python 桌面截图更适合长期低延迟捕获
```

注意：

```text
可能涉及系统 picker / capture border / 权限行为
部分游戏、独占全屏、反作弊环境可能受限
Python 直接调用复杂，推荐由 C++ / Rust / C# capture host 封装
```

### 4.3 DXGI Desktop Duplication / Output Duplication

定位：

```text
低层显示输出复制路线
适合显示器级捕获 / dirty rect 实验 / benchmark
```

优点：

```text
拿到 GPU surface
可获得 dirty rect / move rect
比传统 GDI / Python 截图更接近实时图形链路
```

注意：

```text
偏显示器输出，不是游戏私有 swapchain
窗口级裁剪与坐标映射需要项目自己管理
仍需避免 CPU readback 变成新瓶颈
```

### 4.4 DXGI DuplicateOutput1

定位：

```text
进一步研究 fullscreen / 格式转换性能损耗时的候选路线
```

价值：

```text
可作为 fullscreen capture benchmark 候选
用于判断普通 DuplicateOutput 的格式转换是否成为瓶颈
```

### 4.5 NVFBC / 厂商私有路线

结论：

```text
不建议作为 Automation Studio 主线
```

原因：

```text
Windows 支持状态和分发限制复杂
跨厂商不可移植
容易形成硬件绑定
长期维护风险高
```

### 4.6 Hook 游戏 Present / Game Capture-like

结论：

```text
不作为真实游戏主线
```

允许范围：

```text
只在 toy/self-owned window 或明确受控测试程序中作为实验后端
```

禁止范围：

```text
不注入第三方游戏进程
不绕过反作弊
不做无人值守真实游戏 hook 主线
不把 hook 作为通用 CaptureBackend 的默认能力
```

原因：

```text
反作弊风险
ToS 风险
工程稳定性差
不同引擎差异大
与 clean-room / 通用工具路线冲突
```

---

## 5. FrameSnapshot / FrameHandle / FrameLease 设计建议

Automation Studio 不应只拿“图片”，而应拿“可审计控制证据帧”。

### 5.1 FrameSnapshot 元数据

建议元数据：

```text
FrameSnapshot
  frame_id
  qpc_timestamp
  captured_at_monotonic
  backend_id
  backend_generation
  device_generation
  window_generation
  window_hwnd
  window_pid
  window_title
  output_id
  adapter_luid
  capture_region
  coordinate_space
  content_size
  dpi_scale
  pixel_format
  dirty_rects
  move_rects
  dropped_frames
  frame_age_ms
  copy_bytes
  producer_thread_id
```

### 5.2 GPU FrameHandle

如果走 GPU 路径：

```text
FrameHandle
  frame_id
  shared_texture_handle
  d3d11_texture_desc
  backend_generation
  device_generation
  window_generation
  sync_fence / keyed_mutex info
  acquired_at
  expires_at
  lease_id
```

### 5.3 CPU FrameBuffer fallback

如果走 CPU fallback：

```text
FrameBuffer
  frame_id
  shared_memory_name
  stride
  pixel_format
  width / height
  backend_generation
  device_generation
  window_generation
```

### 5.4 FrameLease 契约

FrameHandle 不是裸纹理，也不是可无限持有对象。

必须遵守：

```text
acquire
→ consume
→ release
```

建议对象：

```text
FrameLease
  lease_id
  frame_id
  consumer_id
  backend_generation
  device_generation
  window_generation
  acquired_at
  expires_at
  released_at
  status
  release_reason
```

状态：

```text
ACTIVE
RELEASED
EXPIRED
INVALIDATED_BY_DEVICE_LOST
INVALIDATED_BY_BACKEND_GENERATION
INVALIDATED_BY_WINDOW_GENERATION
CONSUMER_STALLED
```

必须记录：

```text
FRAME_LEASE_TIMEOUT
FRAME_CONSUMER_STALLED
FRAME_RELEASED
FRAME_INVALIDATED
```

---

## 6. GPU Resource Lifetime / DeviceLost / TDR 风险门

### 6.1 风险判断

GPU 捕获拿到的是 Direct3D / DXGI / WGC 提供的图形资源或 capture surface，不应被当作普通 CPU 图片。

风险不是简单的“游戏原始纹理被销毁后指针必然变成野指针”，而是：

```text
捕获 session / D3D device / adapter / output / swapchain generation 发生变化
→ 旧 FrameHandle 对应的 device 或 surface 不再可用于当前 pipeline
→ 如果旧 generation 的 GPU 资源继续进入推理队列
→ 可能出现 device removed / reset / hang / capture access lost
→ 严重时触发 TDR 或 GPU driver reset
```

用户可见表现可能是：

```text
屏幕黑一下
显卡驱动重置
CaptureHost 崩溃
推理后端崩溃
Python 侧 IPC 断线
```

因此 Native Capture Host 必须与 Python 主程序隔离。CaptureHost 失败时，Python 应收到结构化错误并停止行为层，而不是整个 Automation Studio 物理挂死。

### 6.2 Device Generation Contract

每当以下对象发生重建或不可用：

```text
D3D device
DXGI adapter
DXGI output
WGC session
capture item
window identity
window size / DPI / swapchain generation
```

必须增加：

```text
device_generation += 1
backend_generation += 1
window_generation += 1（如适用）
```

任何旧 generation 的 FrameHandle / DetectionEvent / SceneState 都必须被拒绝。

### 6.3 Device Lost Fail-Closed Contract

捕获或推理层检测到：

```text
DXGI_ERROR_DEVICE_REMOVED
DXGI_ERROR_DEVICE_RESET
DXGI_ERROR_DEVICE_HUNG
DXGI_ERROR_ACCESS_LOST
DXGI_ERROR_INVALID_CALL
capture session closed
window identity changed
output changed
adapter changed
```

必须立即：

```text
停止发布新帧
标记 outstanding FrameLease invalid
清空 latest-only ring buffer
发布 CAPTURE_BACKEND_LOST / DEVICE_LOST diagnostic event
使 DetectionBus 当前 evidence 过期
使 SceneState 过期
通知 BehaviorRuntime 停止
通知 InputOwnership emergency release
尝试重建 capture backend 或进入需要人工处理状态
```

### 6.4 WAIT_TIMEOUT 不是致命错误

`WAIT_TIMEOUT` / frame not updated 类情况不应自动视为设备崩溃。

建议处理：

```text
不发布新帧
更新 dropped / no-update metrics
保持上一帧但 frame_age 继续增长
超过 max_age 后 SceneState 过期
```

### 6.5 TDR 风险降级策略

为了降低 TDR 风险：

```text
禁止长时间 GPU blocking call
禁止无限等待 keyed mutex / fence
禁止在热路径同步等待 UI preview
禁止每帧 register/unregister GPU resource
禁止单帧内堆积多个未释放 GPU work
禁止推理后端在 device lost 后继续吃旧资源
```

每个 GPU 等待必须有 timeout 与 fail-closed 分支。

---

## 7. Explicit GPU Sync / Preprocess Queue 契约

### 7.1 背景

WGC / DXGI 输出常见是 BGRA8 / B8G8R8A8_UNORM 纹理，而 YOLO 输入通常需要：

```text
RGB
resize
letterbox / padding
uint8 → float16 / float32
normalize 0.0～1.0
NCHW / NHWC layout
batch dimension
```

如果流程变成：

```text
GPU capture
→ CPU readback
→ CPU resize / convert
→ GPU upload
→ YOLO
```

则会吃掉 GPU capture 的性能收益。

最终高性能路线应为：

```text
D3D11 texture
→ GPU crop / resize / normalize
→ inference backend
→ DetectionEvent
```

### 7.2 不同后端的同步原语

不同推理后端使用不同同步方式。

#### CUDA / TensorRT / PyTorch CUDA

关注：

```text
D3D11 texture 与 CUDA resource interop
cudaGraphicsD3D11RegisterResource
map / unmap 时机
CUDA stream
CUDA event
external semaphore
避免每帧 register / unregister
```

#### DirectML / ONNX Runtime DirectML

关注：

```text
D3D device
command queue
resource state
fence
DirectML command recording
```

#### D3D11 shared resource

关注：

```text
shared texture handle
IDXGIKeyedMutex
AcquireSync / ReleaseSync
timeout
device generation
```

#### CPU fallback

C1/C2 阶段允许先使用：

```text
CPU shared memory
BGRA buffer
Python / YOLO 后端读取
```

但必须保留 frame_id / timestamp / generation / lease 语义。

### 7.3 Explicit GPU Sync Contract

GPU hot path 不允许依赖隐式同步。

每个阶段必须有明确同步链：

```text
capture copy
→ preprocess
→ inference
→ postprocess / boxes readback
→ DetectionEvent
```

同步对象可为：

```text
fence
event
keyed mutex
CUDA stream
external semaphore
command queue fence
```

每个 wait 必须有：

```text
timeout
failure reason
release path
device lost handling
```

### 7.4 No Per-frame Registration Contract

热路径禁止每帧执行：

```text
创建 D3D device
创建 shared texture
注册 CUDA graphics resource
创建 inference session
重建 model context
创建大块 GPU buffer
```

每帧应只做：

```text
acquire frame
copy / preprocess
enqueue inference
publish DetectionEvent
release frame
```

资源注册与共享对象应尽量复用。

---

## 8. latest-only 原则

实时控制不应排队处理旧帧。

必须采用：

```text
latest-only ring buffer
bounded capacity
old frame drop
consumer backpressure metrics
frame age rejection
```

原则：

```text
宁可掉帧，不可追旧帧。
```

原因：

```text
旧帧对录制视频有价值
但对实时行为控制是毒药
```

行为层必须能够拒绝：

```text
expired frame
stale SceneState
old DetectionEvent
window_generation mismatch
backend_generation mismatch
device_generation mismatch
```

---

## 9. Capture Profiler 先行

在真正实现 Capture Backend v2 前，建议先做：

```text
main.py capture-benchmark
```

或未来等价工具。

对比对象：

```text
mss_fullscreen
mss_roi
wgc_window
wgc_monitor
dxgi_output_duplication
dxgi_dirty_rect
dxgi_duplicate_output1
obs_virtual_camera_or_recording_as_reference_only
```

需要拆分计时：

```text
grab_only_ms
cpu_readback_ms
copy_ms
bgra_to_numpy_ms
crop_ms
resize_ms
rgb_convert_ms
preview_encode_ms
model_preprocess_ms
model_infer_ms
postprocess_ms
bus_publish_ms
scene_build_ms
frame_age_ms
frame_lease_ms
gpu_wait_ms
device_lost_count
frame_invalidated_count
```

统计指标：

```text
avg_ms
p50_ms
p95_ms
p99_ms
max_ms
dropped_frames
copy_bytes
cpu_percent
gpu_copy_ms
gpu_wait_ms
outstanding_leases
lease_timeout_count
end_to_end_detection_ms
```

目标是先判断：

```text
MSS 250ms 是 grab 本体慢
还是转换 / 预览 / 编码 / 模型前处理慢
```

不要在没有 profiler 的情况下盲目重写捕获后端。

---

## 10. 推荐性能目标

阶段性目标：

```text
ROI capture < 8ms
full 1440p capture < 16ms～25ms
capture + preprocess < 20ms
capture + YOLO small model < 40ms
SceneState age < 80ms
```

连续行为目标：

```text
MotionController 消费的 SceneState 不应长期超过 80ms～120ms
dodge / danger zone 等高风险行为需要更低 frame_age
目标追踪可通过 tracker 预测补帧，但不能掩盖 stale evidence
```

稳定性目标：

```text
device lost 后 fail-closed
outstanding lease 最终归零
stop / cancel / timeout 后无 GPU lease 残留
CaptureHost crash 不带崩 Python 主进程
SceneState 过期后连续输入立即停止
```

---

## 11. 与 YOLO / OCR / Template 的关系

Capture Backend v2 不直接等于 YOLO 训练工具。

推荐分层：

```text
CaptureBackend
→ FrameBus
→ PerceptionProvider
→ DetectionBus
→ SceneState
→ BehaviorRuntime
```

各类感知只消费统一帧：

```text
Template Observer
Color Observer
OCR Observer
YOLO Observer
UI Prompt Observer
```

禁止：

```text
YOLO 自己截图
OCR 自己截图
Watcher 自己截图
MoveToTarget 自己截图
```

同一帧应被多 Observer 共享，以保证：

```text
frame_id 一致
timestamp 一致
coordinate_space 一致
backend_generation 一致
device_generation 一致
failure replay 一致
```

---

## 12. 与 GPU 推理路径的关系

Capture Backend v2 最初可先输出 CPU shared memory，降低实现难度。

后续高性能路线：

```text
D3D11 texture
→ GPU crop / resize / normalize
→ ONNXRuntime DirectML / CUDA / TensorRT / PyTorch
→ DetectionEvent
→ DetectionBus
```

核心原则：

```text
大图尽量不进 Python
大图尽量不回 CPU
Python 消费 boxes / labels / confidence / evidence_id
Python 不直接持有 GPU resource lifetime
```

Python 侧最多拿：

```text
frame_id
metadata
CPU fallback buffer handle
DetectionEvent
debug snapshot copy
```

GPU resource 的 claim / release 应在 Native Host 内完成。

---

## 13. 与 UI / Preview 的关系

UI 预览不应参与热路径。

推荐：

```text
hot path:
  CaptureHost → FrameBus → PerceptionProvider → DetectionBus

preview path:
  FrameBus sampled frame → UI Preview
```

UI 可以降频：

```text
preview 5～15 FPS
diagnostic snapshot on demand
failure annotated snapshot on failure
```

不要让：

```text
QPixmap
QImage
PNG encode
preview repaint
```

阻塞 capture / inference / behavior loop。

UI preview 不应长期持有 FrameLease。  
如果需要展示，应复制一份采样帧或请求 debug snapshot copy。

---

## 14. 与训练数据飞轮的关系

Capture Backend v2 会提升数据采集效率，但训练数据仍应走“失败驱动 active learning”。

建议录制内容：

```text
frames/
labels/
trace/
  detection_bus.jsonl
  scene_state.jsonl
  behavior_trace.jsonl
meta.json
```

高价值帧：

```text
检测置信度低
目标切换
目标丢失
行为开始 / 结束
攻击前 / 后
拾取前 / 后
失败帧
卡住恢复帧
人工标记误检 / 漏检帧
```

不要全量保存所有帧作为默认策略。

---

## 15. 安全与权限边界

Capture Backend v2 必须默认关闭，并由显式能力门启用。

必须满足：

```text
default off
explicit capability gate
window identity check
backend generation check
device generation check
stale frame rejection
bounded queue
FrameLease acquire/release
FrameLease timeout cleanup
DeviceLost fail-closed
cancel / stop / timeout cleanup
no leaked shared texture handle
no leaked shared memory
no input state residue
failure snapshot
diagnostic metrics
```

连续控制额外要求：

```text
SceneState 过期后立即停止控制
目标丢失超过门槛后停止
窗口 identity / generation 变化后停止
device_generation 变化后停止
InputOwnership emergency release 可用
post-action observation expected
```

---

## 16. Clean-room / 外部参考边界

允许参考：

```text
OBS 的高层捕获思想
GPU capture / shared texture / source 管理的一般工程概念
Windows 官方 WGC / DXGI 文档
官方 YOLO / OCR / ONNX / CUDA / DirectML 文档
通用日志、叠图、benchmark 思想
```

禁止：

```text
复制 OBS 源码
移植 OBS 插件结构
把 OBS scene/source/schema 作为 Automation Studio 协议
强依赖 libobs 作为核心
复制 Maa / ok-script / 其他自动化项目协议
把外部项目字段名引入 Blueprint v2 / RuntimePlan / DetectionBus
```

如果需要研究 OBS：

```text
只写抽象研究笔记到 docs/research/
不得成为 implementation spec
不得含复制代码、复制 schema、长段协议摘录
```

---

## 17. 推荐实施顺序

### C0 — Capture Profiler

```text
实现 capture-benchmark
拆分 MSS / ROI / preview / convert / infer 各阶段耗时
确认当前瓶颈
```

### C1 — Native Capture Host Skeleton

```text
独立进程或 DLL
支持启动 / 停止 / session
输出 frame metadata
实现 backend_generation / device_generation
实现 heartbeat / crash reporting
实现 DeviceLost diagnostic event
不接行为层
不做 GPU inference
```

### C2 — WGC Backend v0.1

```text
窗口捕获
frame_id / timestamp
CPU shared memory fallback 输出
ROI crop
latest-only
FrameLease / release
session closed / device lost fail-closed
```

### C3 — DXGI Duplication Backend v0.1

```text
显示输出捕获
AcquireNextFrame / ReleaseFrame
dirty rect
frame_age
ACCESS_LOST / WAIT_TIMEOUT 处理
与 WGC benchmark 对比
```

### C4 — FrameBus Integration

```text
Python 侧 FrameBus client
Observer 统一消费 FrameSnapshot
DetectionBus evidence 引用 frame_id
DetectionBus evidence 引用 backend_generation / device_generation
行为层能拒绝 stale frame
```

### C5 — Hot-path Preview Split

```text
UI preview 与捕获热路径分离
预览降频
失败截图按需生成
preview 不持有长期 FrameLease
```

### C6 — GPU Inference Prototype

```text
D3D11 texture → GPU preprocess → model inference → DetectionEvent
先完成 DeviceLost / FrameLease / ExplicitSync 测试
再追求极限性能
```

### C7 — Real-window Toy World Capture Bridge v2

```text
受控 toy window
低延迟捕获
SceneState age gate
MoveToTarget dry-run
no real input
```

---

## 18. 新增测试建议

### 18.1 FrameLease tests

```text
lease_acquire_release_balanced
lease_timeout_invalidates_frame
consumer_stall_does_not_block_stop
old_generation_frame_rejected
preview_sample_does_not_hold_hot_lease
```

### 18.2 DeviceLost tests

```text
device_removed_fail_closed
device_reset_fail_closed
device_hung_fail_closed
access_lost_rebuilds_session
wait_timeout_not_fatal
capture_host_crash_reports_backend_lost
```

### 18.3 Sync / GPU path tests

```text
explicit_sync_required_for_gpu_frame
keyed_mutex_timeout_fail_closed
cuda_interop_no_per_frame_register_guard
gpu_preprocess_queue_order_preserved
old_frame_not_inferred_after_generation_change
```

### 18.4 Behavior safety tests

```text
scene_state_expires_on_device_lost
input_ownership_released_on_capture_backend_lost
stale_detection_event_rejected
continuous_controller_stops_on_generation_change
```

---

## 19. 不应现在做的事

```text
不要在主线 pre-live 审计链未完成时打断主线
不要立即把 OBS 加成硬依赖
不要写真实游戏 hook
不要先写完整通用 capture framework 再验证
不要把视频录制 / 推流 / 编码作为目标
不要让 CaptureHost 直接控制输入
不要让 LLM 或模型直接消费窗口权限
不要让旧帧驱动行为控制
不要一上来就跳到 GPU inference C6
不要让 Python 持有 D3D texture lifetime
不要在没有 DeviceLost / FrameLease / ExplicitSync 测试时做真实连续控制
```

---

## 20. 推荐文件名

建议后续加入项目：

```text
docs/future/Automation_Studio_CAPTURE_BACKEND_V2_OBS_LIKE_GPU_CAPTURE_PLAN.md
```

或：

```text
docs/planning/Automation_Studio_CAPTURE_BACKEND_V2_OBS_LIKE_GPU_CAPTURE_PLAN.md
```

---

## 21. 最终备忘结论

```text
Capture Backend v2 是 Automation Studio 行为实时化的性能地基。
MSS / Python 截图只能作为 fallback 和调试路径。
OBS 证明了 GPU 捕获 / shared texture / 低拷贝路线的价值，
但 Automation Studio 应实现自己的轻量 OBS-like Capture Host。

更新后的关键判断是：

Capture Backend v2 不能只追求 FPS。
它必须以 FrameSnapshot / FrameLease / Device Generation / Explicit Sync /
DeviceLost Fail-Closed / DetectionEvent / DetectionBus / SceneState 为中心。

先做 C0 profiler 与 C1/C2 生命周期安全门，
再做 WGC/DXGI 捕获，
最后才进入 C6 GPU preprocess + GPU inference 热路径。
```
