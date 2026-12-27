# Automation Studio 旧功能迁移总账表

版本：V4.11.0  
定位：旧功能迁移总账表 / Runtime Debug Dock 阶段

## 0. 目的

V4.10.7 已经证明新主线的 `template_image` 资源体验可以稳定增强。接下来在继续迁移功能前，先建立一张总账表，避免旧线能力被遗漏。

这份表的用途：

```text
1. 记录 V4.8.42 Legacy Final 中已经存在或曾经存在的能力。
2. 对照 V4.10.7 当前 Modular Clean / Blueprint v2 / Qt Workbench 状态。
3. 标记哪些能力必须迁移，哪些可以后置，哪些只是参考。
4. 给每个能力指定推荐迁移阶段。
5. 后续每做一个补丁，都同步更新本表状态。
```

## 1. 三条基准线

| 基准 | 定位 | 用途 | 开发策略 |
|---|---|---|---|
| V4.8.42 | Legacy Final / 旧线最终资料库 | 查旧功能、旧行为、旧 UI、旧 Runner、旧 Watcher / Monitor / Capture / Input 逻辑 | 不再作为开发母版 |
| V4.9.0 | Modular Clean 纯净原点 | 判断新架构是否跑偏：Blueprint v2 / NodeSpec / PortSpec / RuntimePlan | 不并行维护，只当架构宪法 |
| V4.11.0 | 当前真实主线 | Qt Workbench、资源系统、画布编辑、底部 Runtime / Debug Dock 继续推进 | 唯一继续开发基准 |

## 2. 迁移原则

```text
1. 旧功能要迁移，但不能直接把旧模型塞进新主线。
2. 不引入 PipelineProject / PipelineNode 作为新主线数据模型。
3. 不在 Blueprint v2 中恢复 recognition_params / action_params。
4. 不写 legacy kind fallback。
5. 不用旧 runner 反向决定 RuntimePlan 结构。
6. NodeSpec 是节点定义唯一事实来源。
7. PortSpec 是端口唯一事实来源。
8. ParamSpec 是表单字段唯一事实来源。
9. RuntimePlan 是运行协议，不是 UI 项目文件。
10. 旧线能力按新架构重建：ResourceService / CaptureService / ImageMatchService / InputService / Runner v2。
11. 每个迁移功能都要有最小 smoke 或 CLI 验收路径。
12. UI 增强不能破坏资源绑定、RuntimePlan 编译、smoke_test。
```

## 3. 状态标记

| 标记 | 含义 |
|---|---|
| 已完成 | 新主线已经实现并通过当前阶段验证 |
| 部分 | 有 NodeSpec / UI / mock / 基础结构，但还没有完整真实能力 |
| 缺失 | 新主线尚未实现 |
| 后置 | 需要做，但不适合当前阶段插入 |
| 待核对 | 旧线可能存在，后续从 V4.8.42 代码/日志再核准 |

## 4. 优先级

| 优先级 | 含义 |
|---|---|
| P0 | 自动化主线必须能力，缺了会影响真实可用 |
| P1 | 重要能力，但可以排在 P0 后面 |
| P2 | 体验增强或高级能力，后置迁移 |
| P3 | 成熟期能力，等主链路稳定后再做 |

---

# A. Blueprint v2 / NodeSpec / RuntimePlan 基础

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| 项目文件保存/打开 | 已有旧蓝图 | 已有 Blueprint v2 保存/打开 | 是 | 保持 Blueprint v2，不兼容旧蓝图 | P0 | 已完成 | 已完成 |
| NodeSpec 注册 | V4.8 后期已有覆盖经验 | 已有 16 个内置 spec | 是 | 从 registry 继续扩展 | P0 | 持续 | 部分 |
| PortSpec 显式端口 | 旧线有 effective ports 兼容包袱 | 已有显式端口 | 是 | 禁止 fallback，所有端口来自 NodeSpec | P0 | 持续 | 部分 |
| ParamSpec 表单 | 旧线有参数表单 | 已有 ParamSpec 驱动基础表单 | 是 | DetailsPanel 按 ParamSpec / resource_type 生成 | P0 | 持续 | 部分 |
| RuntimePlan 编译 | 旧 runner 直跑旧项目 | 已有 Blueprint v2 -> RuntimePlan | 是 | 编译器继续作为唯一桥梁 | P0 | 已完成/持续 | 部分 |
| Minimal Runner | 旧线为 PipelineRunner | 已有最小 runner / mock | 是 | 保留 mock，用于 smoke；真实运行后接 Runner v2 | P0 | V4.12+ | 部分 |
| 资源计数 | 旧线无新资源模型 | 已区分运行资源/项目资源/资源节点 | 是 | 保持 V4.10.6.8 计数语义 | P0 | 已完成 | 已完成 |
| 编译预览 | 旧线报告/JSON 分散 | 已有底部 Debug Dock 编译预览页与 RuntimePlan 原始页 | 是 | 后续接真实 runner trace / failure artifacts | P0 | V4.11 | 部分迁移 |
| 自检运行 | 旧线有运行/单步 | 自检运行结果已输出到底部 Debug Dock | 是 | 后续与 Runtime trace / runner 控制接口合并 | P0 | V4.11~V4.14 | 部分迁移 |
| CLI smoke | 旧线有手动回归 | 已有 tests/smoke_test.py | 是 | 每个补丁必须过 smoke | P0 | 持续 | 已完成 |

---

# B. Qt Workbench / 画布编辑

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| Qt Shell | 旧线 Tk | 已有 Qt 主壳 | 是 | 继续 Qt，不回 Tk | P0 | 已完成 | 已完成 |
| 节点显示 | 旧线 Canvas | 已有 QGraphics 节点卡片 | 是 | 继续优化卡片信息 | P0 | 已完成 | 已完成 |
| 端口显示 | 旧线有端口/连线 | 已有显式端口 | 是 | 端口来自 PortSpec | P0 | 已完成 | 已完成 |
| 连线创建 | 旧线有 | 已有 | 是 | 保持端口合法性检查 | P0 | 已完成 | 已完成 |
| 删除节点/连线 | 旧线有 | 已有 | 是 | 保持 undo/redo | P0 | 已完成 | 已完成 |
| 节点拖动 | 旧线有 | 已有 | 是 | 保持位置保存 | P0 | 已完成 | 已完成 |
| 多选/框选 | 旧线有 | 已有 | 是 | 保持 CSP 风格 | P0 | 已完成 | 已完成 |
| 复制/粘贴 | 旧线有 | 已有 | 是 | 保持分组复制 | P0 | 已完成 | 已完成 |
| 分组框 | 旧线有 | 已有 | 是 | 保持复制、对齐 | P0 | 已完成 | 已完成 |
| 分组折叠 | 旧模型曾有 collapsed 字段 | 未完整 | 可迁移 | 后置，等画布稳定 | P2 | V4.15 | 缺失 |
| 对齐/分布 | 旧线可能有/后期补 | 已有 | 是 | 保持 | P1 | 已完成 | 已完成 |
| 撤销/重做 | 旧线有 | 已有 | 是 | 所有资源编辑/拖拽接入 | P0 | 持续 | 部分 |
| 输入方案 CSP/ComfyUI/UE | 旧线无系统化 | 已有 | 是 | 继续维护 | P1 | 已完成 | 已完成 |
| 节点搜索 | 旧线/规划中 | 左侧搜索基础存在 | 是 | 双击空白、右键搜索、定位 | P1 | V4.11 | 部分 |
| 小地图 | 规划中 | 缺失 | 可迁移 | 复杂蓝图后置 | P2 | V4.15 | 缺失 |
| 回入口/适配全图 | 旧线/规划中 | 待补强 | 是 | Canvas 导航工具 | P1 | V4.11~V4.15 | 缺失 |

---

# C. 资源系统

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| blueprint_v2.resources | 旧线资源散落在节点/路径中 | 已有项目资源库 | 是 | 作为新资源唯一来源 | P0 | 已完成/持续 | 部分 |
| 资源 ID/名称分离 | 旧线不稳定 | 已有 | 是 | ID 稳定引用，name 显示 | P0 | 已完成 | 已完成 |
| 资源节点绑定 resource_id | 旧线 ResourceRef 兼容 | 已有 | 是 | resource.* 节点绑定项目资源 | P0 | 已完成 | 已完成 |
| 资源面板创建资源 | 缺失/旧线分散 | 已有 | 是 | 继续增强 | P0 | 已完成 | 已完成 |
| 资源面板删除资源 | 缺失/旧线分散 | 已有基础 | 是 | 后续加引用检查 | P1 | V4.11 | 部分 |
| 资源详情类型化编辑 | 旧线分散 | 已有 | 是 | 每类资源逐步专用编辑器 | P0 | 持续 | 部分 |
| template_image 编辑 | 旧线模板路径/截图工具 | 已有缩略图、尺寸、存在检测 | 是 | V4.10.7 完成 | P0 | 已完成 | 已完成 |
| template_image 相对路径 | 旧线路径容易散 | 已有项目内相对路径 | 是 | 保持 | P0 | 已完成 | 已完成 |
| color_point_set 编辑 | 旧线多点颜色/采样器强 | 已有表格编辑、颜色块预览、新增/删除/复制；屏幕取点追加基础已接 | 是 | 后续接窗口/截图坐标转换与冻结截图采样器 | P0 | V4.10.8+ | 部分迁移 |
| region 编辑 | 旧线有区域框选/窗口坐标 | 已有结构化 x/y/w/h、坐标空间、摘要、常用预设、屏幕框选；V4.12.6 新增基于 CaptureService 的截图源裁剪验证 | 是 | 后续接识别节点消费与多资源联动 | P0 | V4.10.9~V4.12.6 | 已完成基础迁移 |
| capture_source 编辑 | 旧线有 screen/bound/window 经验 | V4.12.5 已接入 CaptureService 资源页测试，支持 screen_qt/screen_mss/bound_client_crop/bound_mss/bound_printwindow/bound_auto/bound_auto_fast，测试结果进入 Debug Dock 与截图浮窗 | 是 | 后续接实时预览、识别节点消费、资源拖拽 | P0 | V4.12 | 已完成基础迁移 |
| ocr_config 编辑 | 旧线有 OCR 规划/部分能力 | 有资源类型，无引用节点 | 是 | 等 OCR NodeSpec 迁移 | P1 | V4.14 | 部分 |
| PointResource | 旧线有坐标/ActionTarget 经验 | 缺失 | 可迁移 | 作为点击目标资源/点资源 | P2 | V4.13+ | 缺失 |
| YOLO model resource | 旧线有 YOLO 页/模型路径 | 缺失 | 后期 | 先资源化模型路径，后接 YOLOObserver | P2 | V5 | 缺失 |
| 资源拖拽到画布 | ComfyUI 体验方向 | 缺失 | 是 | 自动创建 resource.* 引用节点 | P1 | V4.11 | 缺失 |
| 资源拖到兼容端口 | ComfyUI 体验方向 | 缺失 | 是 | 自动创建引用节点并连线 | P1 | V4.11 | 缺失 |
| 资源引用检查 | 旧线缺少集中管理 | 缺失 | 是 | 删除前提示被哪些节点引用 | P1 | V4.11 | 缺失 |
| 缺失资源扫描 | 旧线故障常见 | template_image 单项已有 | 是 | 项目级资源健康检查 | P0 | V4.11~V4.12 | 部分 |

---

# D. 截图 / 窗口 / 坐标空间

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| CaptureBroker | 旧线已有统一截图/缓存/统计经验 | V4.12.1 建立 CaptureRequest / CaptureResult / CaptureBackend / CaptureService；V4.12.2 接入 screen_mss / bound_mss | 是 | 后续补缓存、统计、artifact 保存 | P0 | V4.12 | 部分迁移 |
| screen 截图源 | 旧线有 | 已有 screen_qt；V4.12.2 新增可选 screen_mss；V4.12.5 可从 capture_source 资源页测试 | 是 | 后续接识别节点消费与性能统计 | P0 | V4.12 | 已完成基础迁移 |
| bound_printwindow | 旧线有 | V4.12.3 已接入 PrintWindow 后端；V4.12.5 可从 capture_source 资源页测试 | 是 | 后续继续实机兼容性诊断 | P0 | V4.12 | 已完成基础迁移 |
| bound_mss | 旧线有 | V4.12.2 新增 bound_mss 后端；mss 未安装时安全报错；V4.12.5 可从 capture_source 资源页测试 | 是 | 后续接实时预览与性能统计 | P0 | V4.12 | 已完成基础迁移 |
| bound_auto | 旧线有 | V4.12.4 新增 bound_auto 质量优先与 bound_auto_fast 速度优先；V4.12.5 可从 capture_source 资源页测试 | 是 | 后续接资源默认策略、运行时 fallback trace | P1 | V4.12 | 已完成基础迁移 |
| node 截图源 | 旧线 watcher fallback 经验 | 缺失 | 后置 | 先真实 screenshot，再做节点截图源 | P2 | V4.14 | 缺失 |
| 窗口枚举 | 旧线有窗口页 | V4.12.0 新增 WindowService v0，Windows 下可枚举可见窗口 | 是 | WindowService + Window Dock | P0 | V4.12 | 部分迁移 |
| 窗口绑定 | 旧线有绑定前台/窗口选择经验 | V4.12.0 新增窗口列表选择绑定，保存 UI 绑定状态 | 是 | WindowService | P0 | V4.12 | 部分迁移 |
| 解绑窗口 | 旧线有 | V4.12.0 已有顶部/运行菜单入口 | 是 | WindowService | P1 | V4.12 | 部分迁移 |
| 客户区坐标转换 | 旧线有 | V4.12.0 WindowService 可读取客户区 screen 矩形；尚未接统一坐标转换 API | 是 | screen/window/capture 坐标工具 | P0 | V4.12 | 部分迁移 |
| region_space | 旧线有 screen/window | 资源有 space 字段 | 是 | 统一 `screen/window/capture` | P0 | V4.12 | 部分 |
| 坐标归一化 | 旧线有各种兼容 | 缺失 | 是 | CoordinateService | P0 | V4.13 | 缺失 |
| 最后截图保存 | 旧线 failure.png | 缺失 | 是 | CaptureService artifact | P0 | V4.14 | 缺失 |
| 截图测试按钮 | 旧线有预览 | 顶部/运行菜单已有手动截图测试；V4.12.5 新增 capture_source 资源页“测试此截图源”，结果进入 Debug Dock「截图 / 窗口」页与画布浮窗 | 是 | 后续接实时预览、模板匹配/颜色验证 | P0 | V4.10.10~V4.12 | 已完成基础迁移 |

---

# E. 视觉识别 / OCR / YOLO

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| RecognitionResult | 旧线 last_found/score/box/center | 当前仅 mock 结果 | 是 | 统一输出结构 | P0 | V4.12 | 部分 |
| TemplateMatch | 旧线真实模板匹配 | 有 NodeSpec，runner mock | 是 | ImageMatchService 接真实 cv2 匹配 | P0 | V4.12 | 部分 |
| WaitTemplateMatch | 旧线真实等待模板 | 有 NodeSpec，runner mock | 是 | 循环识别 timeout/interval | P0 | V4.12 | 部分 |
| MultiTemplateMatch | 旧线/规划中多模板 | 缺失 | 是 | 新增 NodeSpec，支持多资源输入/列表 | P1 | V4.13 | 缺失 |
| 多尺度匹配 | 旧线有经验 | 缺失 | 是 | TemplateMatch 高级参数 | P1 | V4.13 | 缺失 |
| 灰度匹配 | 旧线有/常见 | 缺失 | 可迁移 | TemplateMatch 高级参数 | P2 | V4.13 | 缺失 |
| ROI 区域匹配 | 旧线有 region | 有 region resource 但未真实 | 是 | TemplateMatch 接 region 输入 | P0 | V4.12 | 部分 |
| ColorMatch | 旧线单点颜色 | 有 NodeSpec，能力不完整 | 是 | ColorService + 坐标空间 | P0 | V4.12 | 部分 |
| MultiColorMatch | 旧线多点 all/any/count/ratio | 有 NodeSpec，能力不完整 | 是 | ColorPointSet + match_mode | P0 | V4.10.8~V4.12 | 部分 |
| 颜色容差 | 旧线有 | 有基础/待确认 | 是 | 每点 tolerance + 全局 fallback | P0 | V4.10.8~V4.12 | 部分 |
| 颜色格式兼容 | 旧线有 parser 经验 | 待确认 | 是 | `#RRGGBB/RRGGBB/rgb/tuple` parser | P1 | V4.12 | 待核对 |
| debug_points | 旧线多点失败调试 | 缺失 | 是 | MultiColorMatch 输出失败点/命中点 | P0 | V4.12~V4.14 | 缺失 |
| OCRText | 旧线/规划中 | 缺失 | 是 | OCRService + ocr_config | P1 | V4.14 | 缺失 |
| OCRNumber | 旧线/规划中 | 缺失 | 是 | OCRText 基础上做数字提取/比较 | P1 | V4.14 | 缺失 |
| OCR 区域预览 | 旧线/规划中 | 缺失 | 是 | OCRConfig/Region 资源预览 | P1 | V4.14 | 缺失 |
| YOLO 预览 | 旧线有 YOLO 页 | 新主线缺失 | 后期必须 | 先调试工具，后接 DetectionBus | P2 | V5 | 缺失 |
| YOLOObserver | 旧线未完成/规划 | 缺失 | 后期必须 | DetectionBus 事件源 | P2 | V5 | 缺失 |
| SceneObserver | 规划中 | 缺失 | 后期 | 基于 DetectionBus | P3 | V5+ | 缺失 |

---

# F. 输入动作 / ActionTarget

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| InputService | 旧线有 pyautogui / win32 / directinput 经验 | 缺失真实服务 | 是 | 新建 input_service.py | P0 | V4.13 | 缺失 |
| KeyPress | 旧线真实输入 | 有 NodeSpec，runner log/mock | 是 | 接 InputService | P0 | V4.13 | 部分 |
| KeyDown | 旧线真实输入 | 有 NodeSpec，runner log/mock | 是 | 接 InputService | P0 | V4.13 | 部分 |
| KeyUp | 旧线真实输入 | 有 NodeSpec，runner log/mock | 是 | 接 InputService | P0 | V4.13 | 部分 |
| Hotkey | 旧线/常见 | 缺失 | 是 | 新增 input.hotkey | P1 | V4.13 | 缺失 |
| TypeText | 旧线/常见 | 缺失 | 是 | 新增 input.type_text | P1 | V4.13 | 缺失 |
| MouseMove | 旧线真实输入 | 有 NodeSpec，runner log/mock | 是 | 接 InputService + CoordinateService | P0 | V4.13 | 部分 |
| MouseClick | 旧线真实输入 | 有 NodeSpec，runner log/mock | 是 | 接 InputService + ActionTarget | P0 | V4.13 | 部分 |
| MouseDown | 旧线/常见 | 缺失 | 是 | 新增 input.mouse_down | P1 | V4.13 | 缺失 |
| MouseUp | 旧线/常见 | 缺失 | 是 | 新增 input.mouse_up | P1 | V4.13 | 缺失 |
| MouseDrag | 旧线/动作录制 | 缺失 | 是 | 新增 input.mouse_drag | P1 | V4.13 | 缺失 |
| MouseWheel | 旧线/常见 | 缺失 | 可迁移 | 新增 input.mouse_wheel | P2 | V4.13+ | 缺失 |
| 动作录制 | 旧线有动作录制页 | 缺失 | 后置 | 等 InputService 稳定再做 | P2 | V4.15 | 缺失 |
| DirectInput | 旧线有 activate_foreground_directinput / SendInput ScanCode | 缺失 | 是 | InputService backend | P1 | V4.13 | 缺失 |
| 后台输入 | 旧线有 win32_background 方向 | 缺失 | 可迁移 | 高级 backend，不作第一优先 | P2 | V4.15 | 缺失 |
| 输入安全清理 | 旧线 MouseCleanup/KeyCleanup | 缺失 | 是 | finally 释放按键/鼠标 | P1 | V4.13 | 缺失 |
| ActionTarget | 旧线核心：last_found/watcher_found/node_found/explicit | 缺失标准系统 | 是 | RuntimePlan 标准目标解析器 | P0 | V4.13 | 缺失 |
| explicit_xy | 旧线有 | MouseClick params 有 x/y | 是 | ActionTarget mode | P0 | V4.13 | 部分 |
| last_found | 旧线有 | 缺失真实上下文 | 是 | RecognitionResult -> target resolver | P0 | V4.13 | 缺失 |
| watcher_found | 旧线有 | 缺失 | 是 | Watcher result -> target resolver | P0 | V4.14~V5 | 缺失 |
| node_found | 旧线有 | 缺失 | 是 | 指定识别节点输出结果 | P1 | V4.13 | 缺失 |
| offset_x/y | 旧线有 | 缺失标准化 | 是 | ActionTarget 参数 | P0 | V4.13 | 缺失 |
| random_radius | 旧线有 | 缺失 | 是 | ActionTarget 参数 | P1 | V4.13 | 缺失 |
| box_random | 旧线有 | 缺失 | 是 | box 内随机目标 | P1 | V4.13 | 缺失 |
| 坐标空间选择 | 旧线有 screen/window | 部分散落 | 是 | ActionTarget + CoordinateService | P0 | V4.13 | 缺失 |

---

# G. 逻辑 / 变量 / 计时器 / 状态节点

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| 变量上下文 | 旧线 ctx.vars | 缺失标准 v2 | 是 | RuntimeContext vars | P0 | V4.13 | 缺失 |
| SetVar | 旧线/常见 | 缺失 | 是 | var.set NodeSpec | P0 | V4.13 | 缺失 |
| AddVar | 旧线/常见 | 缺失 | 是 | var.add NodeSpec | P1 | V4.13 | 缺失 |
| EvalExpression | 旧线表达式 | 缺失 | 是 | expression eval + output var | P0 | V4.13 | 缺失 |
| ExpressionCheck | 旧线表达式判断 | 缺失 | 是 | logic.expression_check | P0 | V4.13 | 缺失 |
| IfExpression | 旧线/常见 | 缺失 | 是 | 可并入 ExpressionCheck 或独立 | P1 | V4.13 | 缺失 |
| Always | 旧线 always 判断 | 缺失显式节点 | 可迁移 | logic.always 或通过 start/log 隐式 | P2 | V4.13 | 缺失 |
| TimerStart | 旧线计时器 | 缺失 | 是 | RuntimeContext timers | P1 | V4.13 | 缺失 |
| TimerRead | 旧线计时器 | 缺失 | 是 | 输出 elapsed 或写 var | P1 | V4.13 | 缺失 |
| IfTimer | 旧线计时判断 | 缺失 | 是 | expression 支持 timer 引用 | P1 | V4.13 | 缺失 |
| ConditionGroup | 旧线多条件判断 | 缺失 | 是 | 状态决策节点，条件列表 | P0 | V4.14 | 缺失 |
| WaitAny | 旧线等待任一条件 | 缺失 | 是 | 等待型决策节点，成功输出统一 | P0 | V4.14 | 缺失 |
| Loop / Repeat | 旧线/常见 | 缺失 | 是 | 状态机前先做基础循环节点 | P1 | V4.14 | 缺失 |
| Switch / Branch | 旧线/常见 | 缺失 | 是 | logic.switch / branch | P1 | V4.14 | 缺失 |
| Subflow | 旧线/规划 | 缺失 | 后置 | Runner v2 稳定后做 | P2 | V4.15+ | 缺失 |

---

# H. Watcher / Monitor / 状态机

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| Watcher 配置 | 旧线已有完整 UI/模型 | 缺失新主线 | 是 | 先 Watcher 资源/配置面板，再 runtime polling | P0 | V4.14 | 缺失 |
| Watcher template detect | 旧线有 | 缺失 | 是 | Watcher 调用 ImageMatchService | P0 | V4.14 | 缺失 |
| Watcher node detect | 旧线有 condition_source=node | 缺失 | 是 | 引用识别节点执行检测 | P1 | V4.14 | 缺失 |
| Watcher region_space | 旧线有 | 缺失 | 是 | region/capture_source 资源体系 | P0 | V4.14 | 缺失 |
| Watcher priority | 旧线有 | 缺失 | 是 | Watcher 调度字段 | P1 | V4.14 | 缺失 |
| Watcher cooldown | 旧线有 | 缺失 | 是 | Watcher 状态机字段 | P1 | V4.14 | 缺失 |
| rearm_on_disappear | 旧线有 | 缺失 | 是 | Watcher 状态机字段 | P1 | V4.14 | 缺失 |
| Monitor | 旧线有全局监控/中断 | 缺失 | 是 | Runner v2 前先做配置/只读，再真实运行 | P0 | V4.14~V5 | 缺失 |
| Monitor 状态面板 | 旧线分散 | 缺失 | 是 | Debug Dock/Runtime Dock | P0 | V4.14 | 缺失 |
| 当前执行节点高亮 | 旧线有 | 新主线自检基础/待补 | 是 | Runtime trace -> canvas highlight | P0 | V4.11~V4.14 | 部分 |
| 暂停/继续/停止 | 旧线有 | UI 按钮/runner 能力有限 | 是 | Runner v2 control API | P1 | V4.14 | 部分 |
| 单步运行 | 旧线有 | 自检运行基础/完整单步待补 | 是 | RuntimePlan step API | P1 | V4.14 | 部分 |
| 状态机总控 | 旧线逐渐形成 | 缺失 | 是但后置 | ConditionGroup/WaitAny/Watcher 后再做 | P1 | V4.15 | 缺失 |
| 随机事件/乱入 | 用户规划 | 缺失 | 后置 | 状态机事件节点/概率分支 | P2 | V4.15+ | 缺失 |

---

# I. 调试 / 报告 / Failure artifacts

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| Debug Inspector | 旧线有 | 缺失集中面板 | 是 | 右侧/底部 Debug Dock | P0 | V4.11 | 缺失 |
| Runtime Log | 旧线有 | UI 有基础 | 是 | 底部 Dock 化 | P0 | V4.11 | 部分 |
| RuntimePlan 预览 | 旧线无新协议 | Details 中有 | 是 | 移到底部 RuntimePlan tab | P0 | V4.11 | 部分 |
| 验证结果 | 旧线 validator | UI 有按钮/输出基础 | 是 | Debug Dock 验证页 | P0 | V4.11 | 部分 |
| 自检结果 | 新主线已有 | Details/摘要基础 | 是 | Debug Dock 自检页 | P0 | V4.11 | 部分 |
| RuntimeStats | 旧线有节点耗时/CaptureStats/WatcherStats | 缺失 | 是 | Runner v2 stats | P0 | V4.14 | 缺失 |
| runtime_report.txt | 旧线有 | 缺失完整 | 是 | ArtifactService 写 runs/latest | P0 | V4.14 | 缺失 |
| tuning_advice.txt | 旧线有 | 缺失 | 是 | RuntimeStats 后补建议 | P1 | V4.14 | 缺失 |
| failure.json | 旧线有 debug snapshot | 缺失 | 是 | 失败时保存 snapshot | P0 | V4.14 | 缺失 |
| failure.png | 旧线有 | 缺失 | 是 | CaptureService 保存最后截图 | P0 | V4.14 | 缺失 |
| failure_annotated.png | 旧线有叠图 | 缺失 | 是 | 识别框/点击点/区域叠图 | P0 | V4.14 | 缺失 |
| Trace | 旧线 recent_path | 缺失 | 是 | Runtime trace list | P0 | V4.14 | 缺失 |
| 失败原因可视化 | 旧线有报告雏形 | 缺失集中展示 | 是 | Debug Dock + artifact preview | P0 | V4.14 | 缺失 |
| 识别结果可视化 | 旧线/规划强需求 | 缺失 | 是 | Template/Color/OCR/YOLO 叠图 | P0 | V4.12~V4.14 | 缺失 |
| MonitorSuggest | 旧线有 | 缺失 | 可迁移 | RuntimeStats 后补 | P2 | V4.15 | 缺失 |
| TimeSuggest | 旧线有 | 缺失 | 可迁移 | RuntimeStats 后补 | P2 | V4.15 | 缺失 |

---

# J. 模板库 / 项目管理 / 插件化

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| 内置模板库 | 旧线有模板插入经验 | 缺失新主线完整模板库 | 是 | 核心节点齐后做 | P1 | V4.15 | 缺失 |
| 用户模板 | 旧线有保存链为模板经验 | 缺失 | 是 | blueprint snippet / group snippet | P1 | V4.15 | 缺失 |
| 模板预览 | 规划中 | 缺失 | 是 | 模板卡片 + 依赖检查 | P1 | V4.15 | 缺失 |
| 模板版本号 | 规划中 | 缺失 | 可迁移 | Template metadata | P2 | V4.15 | 缺失 |
| 项目导入/导出 | 旧线有 bundle 经验 | 缺失 | 是 | ProjectBundle v2 | P1 | V4.15 | 缺失 |
| 资源依赖导出 | 旧线路径痛点 | 缺失 | 是 | bundle 带 assets/resources | P1 | V4.15 | 缺失 |
| 稳定点备份 | 旧线有备份经验 | 缺失自动化 | 可迁移 | 保存前/发布前备份 | P2 | V4.15 | 缺失 |
| 插件 Manager | 规划中 | 缺失 | 后期 | OCR/YOLO/LLM/游戏节点包管理 | P3 | V5+ | 缺失 |
| 节点包管理 | 规划中 | 缺失 | 后期 | NodeSpec package registry | P3 | V5+ | 缺失 |
| 自动依赖修复 | 规划中 | 缺失 | 后期 | 成熟期再做 | P3 | V5+ | 缺失 |

---

# K. DetectionBus / Event 架构

| 功能 | 旧线状态 | V4.10.7 状态 | 是否迁移 | 建议迁移方式 | 优先级 | 建议阶段 | 当前状态 |
|---|---|---|---|---|---|---|---|
| DetectionBus | 旧线也未完整 | 缺失 | 后期必须 | V5 统一事件总线 | P2 | V5 | 缺失 |
| EventBus | 规划中 | 缺失 | 后期必须 | 与 DetectionBus / Runner v2 联动 | P2 | V5 | 缺失 |
| frame_id | 旧线缺失/风险项 | 缺失 | 后期必须 | Capture frame lifecycle | P2 | V5 | 缺失 |
| timestamp | 旧线缺失/风险项 | 缺失 | 后期必须 | 所有识别结果带时间 | P2 | V5 | 缺失 |
| ttl/max_age | 旧线缺失/风险项 | 缺失 | 后期必须 | ActionTarget 只消费未过期事件 | P2 | V5 | 缺失 |
| 防旧坐标误点 | 旧线风险项 | 缺失 | 必须 | Event 过期检查 + trace | P2 | V5 | 缺失 |
| YOLOObserver | 旧线有 YOLO 预览，未统一事件 | 缺失 | 后期必须 | DetectionBus event source | P2 | V5 | 缺失 |
| SceneObserver | 规划中 | 缺失 | 后期 | DetectionBus 高级观察器 | P3 | V5+ | 缺失 |
| ActionTarget consume event | 旧线散落 last_found | 缺失 | 必须 | 统一事件消费，不读散落全局状态 | P2 | V5 | 缺失 |
| Event trace | 旧线报告有限 | 缺失 | 必须 | failure trace 显示事件来源 | P2 | V5 | 缺失 |

---

# 5. 修正后的版本路线

## 近期路线

| 版本 | 主题 | 目标 |
|---|---|---|
| V4.10.7.1 | Legacy Feature Migration Matrix | 建立旧功能迁移总账表，防止漏迁 |
| V4.10.8 | ColorPointSet Resource Table Editor | 已完成表格、颜色块、新增/删除/复制点；后续接采样器 |
| V4.10.9 | RegionResource / CaptureSource 基础体验补齐 | region 框选准备、capture source 测试 UI 准备 |
| V4.11 | Debug / Runtime Dock | 日志、验证、自检、RuntimePlan、Trace、错误报告集中到底部 Dock |
| V4.12 | CaptureService + WindowService + ImageMatchService | 真实截图、窗口绑定、模板匹配/颜色匹配测试层 |
| V4.13 | InputService + ActionTarget + Variables | 真实输入、点击目标解析、变量/表达式/计时器 |
| V4.14 | ConditionGroup / WaitAny / Watcher / Failure artifacts | 状态判断、全局监控、运行报告、失败复盘 |
| V4.15 | 模板库 / 导入导出 / 小地图 / 子流程补强 | 大项目可维护性增强 |
| V5.0 | Runner v2 / DetectionBus | 事件生命周期、防旧坐标误点、YOLOObserver |

## 当前暂缓事项

```text
1. 暂缓资源拖拽到端口，等 ColorPointSet / Region / CaptureSource 编辑体验补齐后再做。
2. 暂缓 DetectionBus，等真实截图、识别、ActionTarget、Watcher 都稳定后再做。
3. 暂缓 YOLOObserver，先不要把 YOLO 直接接自动执行主循环。
4. 暂缓插件 Manager，等核心功能迁移完再考虑。
5. 暂缓旧蓝图兼容，不污染 Blueprint v2。
```

---

# 6. 每版补丁必须同步更新的字段

后续每次做功能，都应在本表对应行修改：

```text
V4.10.7 状态 -> 当前版本状态
当前状态 -> 已完成 / 部分 / 缺失 / 后置
建议阶段 -> 如有调整同步修改
```

建议每个版本 changelog 增加：

```text
Migration Matrix:
- 更新了哪些行
- 哪些能力从“缺失”变为“部分”
- 哪些能力从“部分”变为“已完成”
```

---

# 7. V4.10.7.1 验收标准

```text
1. docs/LEGACY_FEATURE_MIGRATION_MATRIX.md 存在。
2. CHANGELOG_V4.10.7.1.md 存在。
3. automation_studio/app_version.py 显示 V4.10.7.1。
4. 不改 RuntimePlan、NodeSpec、资源绑定逻辑。
5. tests/smoke_test.py 通过。
```
