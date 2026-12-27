# Automation Studio — 持续感知、行为控制与 AI 语义桥接后续规划建议

> ARCHIVE_REFERENCE / 非当前施工队列。既有功能先按源码复用，未立项方向不自动成为验收门。
> 当前工作仅由 [P0 执行台账](../planning/KOYORI_PENDING_CLOSURE_LEDGER.md) 排序；原架构/clean-room 约束保留。

> 文档性质：Future Planning / Non-Active Roadmap  
> 建议放置位置：`docs/future/` 或 `docs/planning/`  
> 形成日期：2026-06-16（Asia/Tokyo）  
> 当前主线不变：先完成 Full Torture 封板与第一次 Guarded Game Pilot 真实验证  
> 本文不修改当前版本号、Release Markers、Blueprint v2、RuntimePlan 或 Runner v2 既有语义

---

## 0. 文档目的

Automation Studio 当前已经建立：

```text
Blueprint v2
NodeSpec / PortSpec / ParamSpec
RuntimePlan
Runner v2
DetectionBus
Global Watcher
OCR / YOLO Runtime
SubBlueprint
受控真实输入与 Guarded Game Pilot
```

上述能力足以支撑：

```text
确定性流程编排
单次或等待式识别
事件驱动异常处理
安全动作消费
跨文档子蓝图
失败追踪与复盘
```

但未来若要承载 DNF 一类长时间托管场景，还需要解决新的运行形态：

```text
持续感知
→ 当前场景状态维护
→ 目标追踪
→ 行为选择与抢占
→ 连续运动控制
→ 动作结果验证
→ 异常恢复
```

此外，YOLO、OCR、LLM、本地模型及外部 API 的输出格式各不相同，项目还需要统一的语义转换层，避免任何外部 Provider 直接污染 Blueprint v2、RuntimePlan、Runner 或 DetectionBus 核心协议。

本文记录上述后续方向，作为真实 Pilot 与后续闭环实验后的候选路线，不要求当前主线立即实现。

---

## 1. 当前核心判断

### 1.1 现有地基没有走错

当前地基解决的是第一代自动化运行问题：

```text
可视化编排
确定性执行
识别事件生命周期
安全输入
异常恢复
大型项目拆分
调试与复盘
```

这些仍然是未来所有能力的基础，不应推翻或重新定义。

### 1.2 真正缺少的是中间行为层

未来托管型自动化不能直接写成：

```text
YOLO 检测
→ 按左或按右
→ 攻击
→ 拾取
```

更合理的分层是：

```text
任务编排层
↓
状态机 / 行为层
↓
行为仲裁与目标锁定
↓
连续控制器
↓
安全输入后端
```

感知系统则在旁路持续运行：

```text
截图 / YOLO / OCR / Template / Watcher / API
↓
DetectionBus
↓
SceneState Builder
↓
SceneState / Blackboard
```

### 1.3 LLM 不应进入逐帧控制

LLM 适合：

```text
未知界面分类
任务文本结构化
低频高层策略
异常诊断
Blueprint 修改建议
```

LLM 不适合：

```text
逐帧决定按左还是按右
直接给出任意坐标点击
直接执行任意节点或 Python
绕过 Blueprint 与动作权限门
```

低层移动、攻击、拾取必须由本地确定性控制器完成。

---

## 2. 面向托管任务的蓝图分层

以“登录 → 多角色日常 → 全部完成”为例，最上层蓝图应保持简洁：

```text
开始托管
→ 绑定并检查窗口
→ 登录流程
→ 读取待执行角色列表
→ 角色循环
    → 选择角色
    → 执行角色日常
    → 记录完成
    → 切换下一角色
→ 全部角色完成
→ 安全退出
```

其中以下内容均应为 SubBlueprint：

```text
Login
SelectCharacter
RunCharacterDaily
SwitchCharacter
DungeonRoutine
Combat
CollectLoot
Recover
Settlement
```

主任务蓝图不应平铺：

```text
YOLO 模型
每帧检测
方向键脉冲
技能按键
掉落追踪
敌人追踪
```

这些属于下层服务、状态与控制器。

---

## 3. 未来画布需要表达的连接关系

普通成功线和失败线不足以表达持续感知系统。后续可明确区分以下关系：

### 3.1 执行线

表示步骤顺序：

```text
登录 → 选角色 → 日常 → 换角色
```

### 3.2 数据线

表示类型化数据流：

```text
角色列表 → 角色循环
SceneState → 行为选择器
CurrentTarget → MotionController
```

### 3.3 事件线

表示异步事件与中断：

```text
断线事件 → 网络恢复
角色死亡事件 → 复活流程
副本完成事件 → 结算流程
```

### 3.4 决策提案线

表示 LLM 或策略系统提交候选判断：

```text
DecisionProposal
→ Validator
→ 状态机允许的某个分支
```

YOLO 不应位于主执行线中，而应通过 DetectionBus 与 SceneState 为行为层持续提供数据。

---

## 4. 第二代运行地基候选模块

### 4.1 Runtime Service / Service Scope

用于表达长生命周期后台服务：

```text
进入作用域时启动
作用域存在期间持续运行
退出、失败、停止、取消、超时时统一清理
```

候选对象：

```text
RuntimeService
ServiceScope
ObserverSet
ServiceHandle
ServiceCleanupReport
```

示例：

```text
DungeonServiceScope
├─ Capture Service
├─ Player YOLO Observer
├─ Enemy YOLO Observer
├─ Loot YOLO Observer
├─ Exit YOLO Observer
├─ UI OCR Observer
├─ SceneState Builder
└─ Disconnect / Death Watcher
```

约束：

```text
不得把 Global Watcher 强行扩张成万能后台服务
不得产生无法回收的线程、订阅、事件 lease 或输入状态
必须支持作用域隔离与调试事实源
```

### 4.2 SceneState / Runtime Blackboard

DetectionBus 保存“发生过什么识别事件”；SceneState 表示“当前世界是什么状态”。

候选字段：

```text
player
tracked_enemies
tracked_loot
exit_candidates
current_target
task_state
movement_state
combat_state
last_progress_at
scene_confidence
source_evidence_ids
updated_at
expires_at
```

必须具备：

```text
类型化字段
作用域隔离
来源证据
时间戳与过期策略
置信度
只读快照
订阅更新
跨文档调试可追踪
父子蓝图明确读写权限
```

禁止恢复散落式：

```text
last_enemy
last_loot
last_player
last_target
```

### 4.3 Target Tracker / Target Lock

持续 YOLO 输出需要从逐帧检测转换成短期目标身份：

```text
DetectionItem
→ track_id
→ 连续存在时间
→ 短时丢失容忍
→ 当前位置与速度估计
→ 当前锁定状态
```

最小能力：

```text
同一目标跨帧关联
连续命中门槛
短时遮挡容忍
锁定超时
目标切换惩罚
目标不可达标记
```

### 4.4 Behavior Lifecycle

托管行为不只是普通函数调用，需要明确生命周期：

```text
Idle
Starting
Running
Suspended
Preempted
Succeeded
Failed
Cancelled
```

候选对象：

```text
BehaviorTask
BehaviorHandle
BehaviorResult
PreemptionPolicy
ResumePolicy
```

示例：

```text
CollectLoot 正在运行
→ 出现高优先级敌人
→ CollectLoot 被 Preempted
→ Combat 启动
→ Combat 完成
→ 根据 ResumePolicy 决定恢复拾取或返回主路线
```

### 4.5 Behavior Arbiter / Utility Selector

用于持续比较候选行为，而不是把 ConditionGroup 扩张成 AI 引擎。

示例：

```text
继续攻击当前敌人 = 92
切换到新敌人       = 86
拾取稀有掉落       = 70
前往出口           = 45
沿路线前进         = 20
```

必要机制：

```text
优先级
Utility 分数
最短保持时间
切换惩罚
目标锁定
冷却时间
高优先级抢占
决策原因码
候选评分调试视图
```

### 4.6 Continuous Controller

将高层行为意图转换为持续输入状态。

候选控制器：

```text
MotionController
CombatController
InteractionController
```

MotionController 接收：

```text
目标引用
目标位置
停止半径
最大持续时间
移动模式
卡死判定
```

并周期性读取最新 SceneState，产生短时 MotionIntent，而不是由蓝图手写大量：

```text
KeyDown
Wait
KeyUp
```

### 4.7 Input Ownership / Key State Reconciler

连续控制必须有统一输入所有权，避免多个行为同时持有冲突键位。

需要保证：

```text
同一时间只有合法控制器持有方向键
行为切换时释放旧键
stop / cancel / timeout / crash recovery 时全部释放
左、右等冲突状态不能同时残留
实际键状态与期望键状态可对账
```

候选对象：

```text
InputLease
InputOwner
DesiredKeyState
ActualKeyState
KeyStateReconciler
EmergencyReleaseAll
```

---

## 5. 感知、决策与控制频率分离

持续系统不能让所有层都按 YOLO 帧率运行。

候选频率：

```text
截图 / YOLO：       20～60 Hz（按性能动态调整）
目标追踪：           20～60 Hz
运动控制：           10～20 Hz
行为仲裁：            2～5 Hz
高层任务决策：      0.2～1 Hz
LLM：                仅事件触发
```

必须提供：

```text
最小稳定帧数
行为保持时间
状态去抖
目标消失容忍
重新评估周期
过载降频
旧状态拒绝
```

---

## 6. 路线与自主行为的混合模式

首版不建议完全自主探索。

推荐：

```text
预设路线 = 默认行为
YOLO 目标 = 可选中断
行为仲裁 = 判断是否偏离路线
行为完成 = 返回路线锚点或继续主方向
```

示例：

```text
FollowRoute(route_A)
├─ enemy interrupt     → Combat
├─ rare_loot interrupt → CollectLoot
├─ disconnect interrupt→ RecoverNetwork
└─ stuck interrupt     → RecoverPosition
```

导航来源可逐步支持：

```text
画面相对导航
小地图导航
视觉锚点路线
结构化坐标 / 合法 API 导航
```

---

## 7. 行为闭环示例

### 7.1 拾取闭环

```text
选择掉落目标
→ 锁定 track_id
→ MoveToTarget
→ 到达拾取范围
→ 停止移动
→ 执行拾取
→ 重新观察
→ 确认掉落消失或获得提示
→ 成功
```

失败分支：

```text
目标仍存在
→ 微调位置
→ 限定次数重试
→ 标记不可达或放弃
```

### 7.2 战斗闭环

```text
选择威胁目标
→ 锁定目标
→ 调整朝向与距离
→ 执行攻击策略
→ 重新观察
→ 敌人仍存在 / 死亡 / 丢失
→ 继续、换目标或结束
```

### 7.3 路线恢复闭环

```text
临时行为完成
→ 查询最近路线锚点
→ 判断当前偏移
→ 返回路线或直接进入下一锚点
→ 恢复 FollowRoute
```

---

## 8. AI / API Semantic Bridge

Automation Studio 核心不应内置完整模型工具链。核心只提供协议、适配器与校验。

推荐结构：

```text
YOLO / OCR / LLM / 外部 API / 本地模型
                    ↓
              Provider Adapter
                    ↓
       Automation Studio 标准语义对象
                    ↓
       Blueprint / DetectionBus / DataBus
                    ↓
             RuntimePlan / Runner
```

### 8.1 Provider 类型

```text
PerceptionProvider
ReasoningProvider
DataConnector
GenerationProvider
```

### 8.2 标准语义对象

建议逐步建立：

```text
ObservationEvent
EvidenceReference
DecisionProposal
BehaviorIntent
MotionIntent
InteractionIntent
ActionIntent
CommandResult
BlueprintPatchProposal
```

### 8.3 注册表

```text
SchemaRegistry
CapabilityRegistry
ReasonCodeRegistry
ProviderRegistry
```

### 8.4 Provider Capability Manifest

Provider 应声明：

```text
provider_id
provider_type
capabilities
input_schemas
output_schemas
streaming
region_support
side_effects
authentication requirements
cost / rate-limit metadata
```

蓝图、Runner 与 UI 只消费标准 Schema，不依赖 Ultralytics、ONNX、TensorRT 或某个云 API 的原始字段。

---

## 9. LLM 的正确接入边界

### 9.1 设计期 LLM

输出：

```text
BlueprintPatchProposal
```

流程：

```text
LLM 提议
→ Blueprint Schema 校验
→ NodeSpec / PortSpec 校验
→ RuntimePlan 编译
→ 静态检查
→ Dry-run / 模拟
→ 展示差异
→ 人工批准
→ 保存新版本
```

### 9.2 运行期 LLM

只能在蓝图提前给出的允许选项中提交：

```text
DecisionProposal
```

内容应包括：

```text
selected_option
reason_code
evidence_ids
confidence
assumptions
```

禁止：

```text
任意坐标点击
任意节点执行
任意 Python
绕过动作白名单
绕过证据新鲜度
绕过人工批准要求
```

### 9.3 原因分类

原因分三层：

```text
事实证据：系统产生并可验证
系统原因码：有限枚举
自然语言解释：只供人阅读
```

候选原因码：

```text
SCHEMA_INVALID
EVIDENCE_MISSING
EVIDENCE_STALE
LOW_CONFIDENCE
CONFLICTING_EVIDENCE
RESOURCE_MISSING
CAPABILITY_DENIED
POLICY_BLOCKED
NO_VALID_BRANCH
ACTION_EFFECT_NOT_OBSERVED
PROVIDER_TIMEOUT
PROVIDER_UNAVAILABLE
MODEL_OUTPUT_INVALID
GOAL_NOT_SATISFIED
```

真正影响执行的是原因码、证据引用、置信度与被选择的合法分支，不是 LLM 的自然语言说明。

---

## 10. 自动纠错边界

### 10.1 引擎自动处理

```text
Schema 错误
端口不兼容
资源缺失
事件过期
坐标空间不一致
Provider 能力不匹配
权限拒绝
```

### 10.2 蓝图负责处理

```text
识别失败重试
网络弹窗恢复
点击后无变化
OCR 置信度不足
API 超时与退避
任务级恢复逻辑
```

### 10.3 LLM 只能提议

```text
新增未知弹窗识别
建议新的恢复分支
建议阈值、timeout 或重试次数调整
建议调用现有子蓝图
```

初期禁止运行中偷偷改图。

后期可考虑只对白名单小改动自动应用：

```text
阈值微调
timeout 微调
限定次数重试
无副作用资源切换
```

结构性修改、真实输入权限变化、购买、删除、发送内容等动作必须人工确认。

---

## 11. 实验驱动的实施顺序

### 阶段 A：保持当前主线

```text
Full Torture 封板
→ 第一次 Guarded Game Pilot
→ 单次真实识别
→ 单次真实动作
→ 动作后真实验证
```

本文不得阻塞此阶段。

### 阶段 B：最小连续移动实验

只实现：

```text
持续检测角色与目标
→ 判断目标位于左侧或右侧
→ 短脉冲移动
→ 再检测
→ 接近后停止
```

目标不是完整 DNF，而是暴露真实参数：

```text
帧率
识别延迟
坐标抖动
按键脉冲长度
过冲
摄像机移动
目标短时丢失
停止半径
```

### 阶段 C：第二代最小地基 v0.1

根据阶段 B 结果，只实现真正需要的最小对象：

```text
ObserverScope v0.1
SceneState v0.1
TargetLock v0.1
MotionController v0.1
InputOwnership v0.1
```

暂不设计完整通用 Behavior Engine。

### 阶段 D：敌人、掉落与路线中断

验证：

```text
默认沿路线移动
→ 有敌人进入战斗
→ 敌人消失后拾取
→ 拾取完成后回到路线
```

在此阶段收集真实需求后，再设计：

```text
BehaviorLifecycle
BehaviorArbiter
UtilitySelector
PreemptionPolicy
ResumePolicy
```

### 阶段 E：Semantic Bridge Foundation

最小切片：

```text
ObservationEvent
EvidenceReference
Provider Capability Manifest
SchemaRegistry
DecisionProposal
ReasonCodeRegistry
输出 Validator
一个 YOLO Adapter 示例
一个 LLM 受限分支选择示例
一个 API Connector 示例
```

### 阶段 F：LLM 诊断与蓝图优化

```text
Observation
→ Decision
→ Action
→ Outcome
```

形成结构化历史后，再开发：

```text
失败报告自动分析
阈值建议
恢复分支建议
BlueprintPatchProposal
修改前后差异
版本回滚
```

---

## 12. 每阶段验收原则

所有新能力必须同时满足：

```text
默认关闭
显式能力门
精确 Schema
作用域隔离
可停止
可取消
可超时
无线程泄漏
无事件 lease 泄漏
无输入状态残留
可生成调试快照
可确定性回放或使用固定输入夹具
不破坏现有 Blueprint v2 / RuntimePlan / Runner 分层
```

连续控制额外要求：

```text
紧急释放全部按键
窗口 identity / generation 仍有效
SceneState 过期后立即停止控制
目标丢失超过门槛后停止
动作结果未观察到时 fail-closed
```

---

## 13. 明确禁止事项

```text
禁止把 YOLO 原始后端字段写进 Blueprint v2
禁止让 LLM 直接驱动真实输入
禁止让每个节点维护自己的 last_* 世界状态
禁止把 ConditionGroup 扩张成通用行为引擎
禁止把 Global Watcher 扩张成全部后台服务的容器
禁止在第一次 Pilot 前凭想象一次性实现完整 Agent
禁止自动修改正在运行的蓝图
禁止多个控制器同时无仲裁地持有输入
禁止把模型权重、API SDK、CUDA 环境全部塞入核心源码包
```

---

## 14. 建议的项目文件结构

未来可考虑：

```text
automation_studio/
  runtime_services/
    scope.py
    lifecycle.py
    registry.py

  scene_state/
    models.py
    store.py
    builder.py
    snapshots.py

  tracking/
    target_tracker.py
    target_lock.py

  behaviors/
    models.py
    lifecycle.py
    arbiter.py
    utility.py

  controllers/
    motion.py
    combat.py
    interaction.py
    input_ownership.py

  providers/
    manifests.py
    registry.py
    adapters/

  semantic_bridge/
    schemas.py
    validators.py
    reason_codes.py

  diagnostics/
    behavior_trace.py
    scene_snapshot.py
```

此目录仅为候选形状，必须在真实实验后再确认，不应现在按目录先造空架构。

---

## 15. Git 与源码治理建议

### 15.1 现在就应建立 Git

Git 的价值不只是备份，而是：

```text
可追踪每次修改
可比较版本差异
可回退稳定点
可为每次本机全绿建立 Tag
可保留长期开发证据链
可把源码与发布压缩包分离
```

推荐先建立私有远程仓库。

### 15.2 推荐分支与 Tag

个人开发阶段保持简单：

```text
main
  只保存本机完整回归通过的稳定基线

dev/<version-or-feature>
  当前正在开发与定向测试的版本
```

稳定流程：

```text
开发分支完成
→ 定向测试
→ 本体本机完整回归
→ 合并 main
→ 建立 annotated tag
→ 生成完整源码包和覆盖包作为 Release Asset
```

Tag 示例：

```text
v4.36.17.2
v4.36.18
```

### 15.3 不建议直接提交的内容

```text
.venv/
__pycache__/
.pytest_cache/
runs/
临时截图
失败截图中的私人信息
本地游戏资源
模型权重
API Key
.env
本地窗口配置
用户个人路径
打包后的历史 zip
```

完整源码包和覆盖包更适合作为 Release 资产或独立备份，不应让 Git 历史被重复压缩包撑大。

### 15.4 建议立即增加

```text
.gitignore
README.md
COPYRIGHT.md
THIRD_PARTY_NOTICES.md
DEPENDENCIES.md 或 SBOM
SECURITY.md
```

当前若不打算开源，不必添加 MIT、Apache 等开放许可证。

建议明确写：

```text
Copyright © 2026 <权利人名称>. All rights reserved.
Private and proprietary source code. No permission is granted to copy,
modify, distribute, sublicense, or use this software except with prior
written authorization from the copyright holder.
```

实际权利人名称必须使用未来能够证明身份、申请登记和签署合同的一致姓名或主体名称。

### 15.5 提交记录规范

每个提交尽量表达一个完整变更：

```text
feat: add guarded pilot post-capture verification
fix: use system temporary directory for abort marker
refactor: isolate output backend capability catalog
release: promote V4.36.17.2 stable baseline
```

稳定 Tag 建议使用 annotated tag，并在说明中记录：

```text
APP_VERSION
本机回归结果
Torture profile / seed
主要契约名
完整源码包文件名
已知限制
```

---

## 16. 版权与登记治理建议

### 16.1 著作权不依赖登记才产生

软件代码完成创作后通常已经受到著作权保护。登记的主要价值是：

```text
形成权属与创作时间的辅助证据
便于争议处理
便于商业合作、转让、融资或许可
便于部分地区的软件产品手续
```

Git 历史、稳定 Tag、发布包、设计文档和登记证书相互补充，但 Git 本身不等于官方版权登记。

### 16.2 推荐时间点

不建议每个小版本都登记。

更合理的是：

```text
现在：建立私有 Git 与权属证据链
第一次真实闭环稳定后：冻结一个可独立运行的登记版本
准备公开、商业化、合作或融资前：办理正式软件著作权登记
重大断代版本：评估是否再次登记
```

候选登记版本应具备：

```text
明确软件名称
一致版本号
可运行源码
用户说明书 / 设计说明书
依赖与第三方代码清单
权利人身份一致
稳定的发布日期或完成日期
```

### 16.3 中国登记路线

若以中国自然人或中国主体办理，可研究中国版权保护中心的计算机软件著作权登记。

申请前应整理：

```text
申请表
源程序鉴别材料
软件文档鉴别材料
身份证明
合作开发、受让或第三方授权证明（如适用）
```

实际办理时必须按届时中国版权保护中心的最新要求核对，不应只依赖中介宣传。

### 16.4 日本登记路线

若以后以日本主体运营或商业化，可研究日本文化厅的程序著作物登记制度。

日本的创作年月日登记用于在无反证时推定程序在登记日期创作，并不是“登记后才产生著作权”。是否值得办理，应结合未来主体、发布地、合作方与商业计划决定。

### 16.5 AI 辅助开发与第三方依赖

本项目大量使用 AI 辅助开发时，必须保留：

```text
用户提出的功能目标与架构决策
人工选择、审查、修改与组合记录
测试与验收记录
Git commit 历史
第三方代码来源与许可证
模型、SDK、字体、图标与素材来源
```

在任何版权登记、商业合同或公开声明中，不应把第三方代码、受限制素材或无法确认权利的内容错误申报为完全独立原创。

AI 服务条款中的“输出归用户”不自动消除：

```text
输出可能与他人相似
第三方代码许可证义务
各法域对纯 AI 生成内容可版权性的差异
登记机关对实际作者与创作过程的要求
```

因此正式登记前应先做一次权属与第三方依赖审计。

---

## 17. 建议的治理执行顺序

```text
1. 不打断当前 Torture / Pilot 主线
2. 建立本地 Git 仓库
3. 清理不应入库的运行产物与秘密
4. 建立私有远程仓库
5. 将当前稳定基线作为 main 初始提交
6. 建立 v4.36.17.2 annotated tag
7. 后续每次全绿后合并 main 并打 Tag
8. 第一次完整真实闭环稳定后冻结候选登记版本
9. 完成第三方依赖与权属审计
10. 再决定中国、日本或未来公司主体下的正式登记
```

---

## 18. 最终路线标记

```text
DOCUMENT_STATUS=FUTURE_PLANNING_NON_ACTIVE
CURRENT_MAINLINE_UNCHANGED=True
CURRENT_MAINLINE=FULL_TORTURE_THEN_GUARDED_GAME_PILOT
NEXT_ARCHITECTURE_DISCOVERY_METHOD=REAL_WORLD_EXPERIMENT_DRIVEN
SECOND_GENERATION_RUNTIME_FOUNDATION_CANDIDATE=True
CONTINUOUS_PERCEPTION=True
SCENE_STATE_REQUIRED=True
TARGET_TRACKING_REQUIRED=True
BEHAVIOR_LIFECYCLE_CANDIDATE=True
CONTINUOUS_CONTROLLER_REQUIRED=True
INPUT_OWNERSHIP_REQUIRED=True
SEMANTIC_BRIDGE_REQUIRED=True
LLM_DIRECT_REAL_INPUT=False
GIT_RECOMMENDED_NOW=True
PRIVATE_REMOTE_REPOSITORY_RECOMMENDED=True
COPYRIGHT_REGISTRATION_RECOMMENDED_AFTER_STABLE_REAL_CLOSURE=True
```

---

# 结论

Automation Studio 当前不需要推翻已有架构，也不应立即把完整 AI Agent、训练器或模型环境塞入核心源码。

正确方向是：

```text
先完成真实 Pilot
→ 做最小持续移动闭环
→ 由实测决定 SceneState、TargetLock、MotionController 与 InputOwnership 的最小形状
→ 再加入行为抢占与 Utility 仲裁
→ 最后建立 Provider / Semantic Bridge，让 YOLO、OCR、LLM 与 API 通过统一 Schema 接入
```

项目治理方面，应当现在就建立私有 Git 与稳定 Tag 体系；官方软件著作权登记可放在第一次完整真实闭环稳定、准备公开或商业化之前办理。
