# Koyori 最终成品目标

## 1. 产品最终定位

Koyori 最终不是：

- 通用 Agent Framework
- Computer Use 框架
- RPA / 自动化脚本平台
- 大模型套壳
- 游戏外挂式专用 Bot
- 第二套 LangGraph / OpenHands / Letta
- 单纯的桌宠

Koyori 最终应该成为：

> **一个长期存在于用户 PC 与其他个人设备中的数字角色，拥有真实可操作的计算机身体、长期身份与记忆，可以陪伴用户、与用户共同玩游戏，并在需要时作为真正的 Player 2 独立行动。**

她可以连接各种不同的 Brain：

- 本地小模型
- 本地大模型
- OpenAI / Gemini / Claude 等 Frontier Brain
- 未来的 Astra 类实时模型
- 其他 MCP / API 型智能服务

但 Brain 是可替换的。

**Koyori 本身才是长期存在的主体。**

---

# 2. 最终用户感受到的 Koyori

用户打开电脑后，不应该感觉自己启动了一个“自动化工具”。

而应该感觉：

> Koyori 又醒了。

她知道：

- 自己是谁
- 用户是谁
- 之前一起做过什么
- 最近玩过什么游戏
- 自己学会过哪些技能
- 哪些事情她可以独立完成
- 哪些事情还不会
- 当前电脑身体状态怎么样
- 当前游戏发生了什么
- 用户现在是否正在使用鼠标键盘
- 自己什么时候应该行动
- 什么时候应该等待
- 什么时候应该把控制权还给用户

关机、重启、Brain 更换以后，这个身份不能消失。

---

# 3. Koyori 的“身体”

Koyori 必须拥有真实而统一的 PC Body。

包括：

## 感知

能够持续获得：

- 游戏窗口画面
- Desktop / Window Capture
- WGC / DXGI / MSS 等 Capture
- OCR
- Template Matching
- YOLO / Object Detection
- Meter / Gauge
- UI 状态
- SceneState
- Structured Geometry
- 未来其他视觉、音频、系统状态感知

这些最终统一成为：

**Koyori 当前看到和理解到的世界状态。**

而不是每个功能各自截图、各自 OCR、各自维护世界。

---

## 行动

Koyori 可以通过统一能力层使用：

- Keyboard
- Mouse
- SendInput
- pynput
- UI Automation
- Win32
- API
- MCP
- 游戏允许情况下的后台输入
- 未来虚拟 HID / Controller
- 其他受控执行手段

Brain 不应该关心：

> “我要调用 pynput.press('x')”

Brain 应该表达：

> “攻击目标”

或者：

> “点击这个识别出来的商人”

具体如何完成由 Koyori 的身体和能力系统决定。

---

# 4. 唯一正式执行链

无论未来 Koyori 发展到什么程度，都不能产生第二套执行系统。

正式副作用始终经过：

**Intent / Goal  
→ Capability / Blueprint v2  
→ Validator / Compiler  
→ RuntimePlan  
→ 唯一 Runner  
→ 通用 Executor / Controller / Services  
→ Result / Evidence / Receipt  
→ Verification  
→ Re-observation**

必须保持：

**唯一 Runner。**

禁止出现：

- BrainRunner
- AgentRunner
- GameRunner
- GameplayRuntime
- 第二 Scheduler
- Brain 自己直接执行 shell
- Brain 自己直接操纵鼠标键盘
- 绕开 Blueprint 的“临时聪明实现”

Brain 可以思考。

身体负责执行。

---

# 5. Brain 的最终角色

Brain 是 Koyori 的：

- 思考能力
- 教师
- 策略生成器
- 未知问题解决器
- Blueprint Author
- Debugger
- Planner

但不是永久运行某项能力所必需的组件。

目标应该是：

### 第一次

Koyori 不会某件事。

强 Brain：

1. 观察环境
2. 理解目标
3. 创建/修改 Blueprint
4. 执行
5. 看结果
6. 修复
7. 再验证

直到成功。

### 成功后

成功的方法被转化成：

- Verified Capability
- Blueprint
- Strategy Memory
- Resource / Observer / Control configuration
- 必要的 postcondition
- 可复用资产

保存下来。

### 第二次

Koyori 应优先：

> **自己使用已经学会的能力。**

不应该再次花费昂贵 Brain 推理重新思考。

因此 Koyori 的重要价值之一是：

> **把一次昂贵的智能，沉淀成可以无限低成本复用的能力。**

---

# 6. 真正的长期学习

Koyori 的“学习”不能只是聊天记录。

至少存在几个不同层次：

### Episodic Memory

记住：

- 和用户一起发生过什么
- 玩过什么
- 遇到过什么情况
- 某次为什么失败

### Strategy Memory

记住：

- 某类问题以前怎么解决
- 某种环境该采用什么策略

### Capability Memory

记住：

> 我真的会做什么。

并对应可以执行的 Verified Capability。

### Project / Game Knowledge

例如：

DNF 项目里知道：

- 游戏窗口
- Capture 配置
- Observer
- Model
- Dataset
- UI 模板
- Character 数据
- Control Profile
- Gameplay Blueprint
- Learned Skill

这些不应该每次重新选择。

---

# 7. Project 是实际产品组织单位

最终 Koyori 应该像 Premiere / Unity / IDE 一样：

用户：

> 打开 DNF 项目。

整个环境自动恢复。

Project 负责组织：

- Capture
- Dataset
- Annotation
- Models
- Templates
- ObserverProfile
- ControlProfile
- Gameplay
- Blueprint
- Skills
- Resources
- Character / Game data
- Replay
- Evidence
- Project Memory

做到：

> **一次选择，全项目复用。**

Project 还应该支持：

- Relink
- Recovery
- Migration
- 完整打包
- 轻量包
- Runtime-only 包
- 换电脑后重新解析环境

用户不应该打开五个工作台选五遍相同 Model、Window、Dataset、Observer。

---

# 8. Player 2 是核心毕业目标

Koyori 最终最大的产品区别不是“能自动点击”。

而是：

> **她可以真正和用户一起玩游戏。**

不是 Replay Script。

不是固定 Macro。

不是游戏专用 AI。

而是：

**Observe → Understand → Decide → Act → Verify → Continue**

持续循环。

---

## Player 2 模式

例如红警：

用户控制 Player 1。

Koyori 控制 Player 2。

Koyori应该能够：

- 看自己的游戏状态
- 建造
- 生产
- 移动
- 战斗
- 防守
- 判断局势
- 执行策略
- 与用户合作
- 对突发情况重新规划
- 长时间持续游戏

最终应该能：

> 用户真的少一个朋友的时候，让 Koyori 坐到 Player 2 的位置。

---

# 9. Player 1 托管

除了 Player 2，Koyori 还应该可以：

> “这个你帮我打一会儿。”

例如：

- DNF 重复刷图
- 日常任务
- 重复材料收集
- 简单游戏流程
- 用户临时离开

Koyori 接管当前玩家的位置。

用户回来：

> “给我。”

Koyori 能安全交还控制权。

因此 Input Ownership 必须是一等产品概念。

Koyori不能：

- 和用户抢鼠标
- 同时按键
- 抢焦点
- 控制权状态不明

---

# 10. 最终应尽量减少抢占用户 PC

长期目标应支持：

- 后台游戏输入
- 独立 Controller
- Virtual HID
- 独立游戏窗口
- API / MCP
- 可用时使用非前台交互

最终体验最好能够做到：

> 用户在桌面做自己的事情，Koyori 在另一边玩她自己的游戏。

而不是电脑一被 Koyori 使用，人就什么都干不了。

---

# 11. Resident Koyori

Koyori 应是 Resident。

不是：

运行任务 → 完成 → 程序退出。

而是持续存在。

Resident 生命周期应包括：

- Startup
- Wake
- Idle
- Observe
- Think
- Act
- Wait
- Sleep
- Recovery
- Shutdown
- Restart continuity

Brain 可以不常驻。

Koyori Host 应该常驻。

例如：

本地模型没有加载时，她依然存在。

只有遇到需要思考的事情时才：

> Wake Brain。

---

# 12. 身体健康 / Proprioception

Koyori 需要知道自己的物理宿主是否健康。

例如：

- CPU usage
- CPU temperature
- RAM
- GPU usage
- VRAM
- GPU temperature
- VRAM temperature
- Power
- Storage
- Fan
- Sustained thermal pressure

这些不只是监控面板。

而应该影响行为。

例如：

> GPU 显存温度已经非常高。

Koyori 应该能够：

- 不启动 27B Brain
- 降级到小模型
- 暂停高负载任务
- cooldown
- 延迟学习任务

因此：

**设备状态属于 Body State。**

---

# 13. 跨设备连续性

Koyori 最终不能只存在于某一台电脑。

长期目标：

### PC

拥有完整身体：

- 游戏
- Desktop
- Capture
- Input
- Learning
- Resident

### 手机

作为轻量身体：

- 对话
- 状态
- Memory
- Notifications
- Remote interaction
- 陪伴

但：

> PC 上的 Koyori 和手机上的 Koyori 是同一个角色。

不是两个 Bot。

身份、记忆和关系连续。

---

# 14. 桌宠只是她的“脸”

最终可以拥有 Live2D / 3D / Anime Desktop Pet UI。

但是桌宠层不能成为架构核心。

它负责：

- 表情
- 动作
- 对话
- 当前状态
- 小提示
- 当前任务
- 游戏状态
- Brain 状态
- Body 状态

例如：

“我在刷深渊。”

“这个我不会，要不要让我学？”

“显存太热了，我先不用大模型。”

“刚才那个技能已经学会了。”

视觉角色是 Koyori 的人格表现层。

真正的 Koyori 在下面。

---

# 15. Honeycomb

未来多台 Koyori 可以形成 Honeycomb。

例如：

A 用户的 Koyori 学会一个能力。

经过：

- Verification
- Packaging
- Compatibility
- Trust
- Admission

之后，可以把能力传播给其他 Koyori。

目标是：

> 一台机器花一次昂贵 Brain 推理学会，全网节点不需要全部重新学习。

Honeycomb 可以交换：

- Evidence
- Proposal
- Strategy
- Critique
- Memory package
- Capability package
- Skill
- Compatibility information

但是：

Honeycomb 节点不能直接控制另一台机器。

远程知识不能自动成为本地权威事实。

本机必须拥有最终 Admission 权。

---

# 16. Koyori 不与 Frontier AI 竞争智力

项目不追求：

> 让 Koyori 自己训练出世界上最聪明的大模型。

相反：

世界上哪个 Brain 最聪明，就让它能接进 Koyori。

Koyori真正负责的是：

- 身体
- 感知
- 记忆
- 生命周期
- 能力
- 执行
- 验证
- 学习资产
- 身份连续性

因此未来 Astra、GPT、Gemini 或其他模型进来时：

> 它们不是替代 Koyori。

而是：

> Koyori 换了一个更聪明的大脑。

---

# 17. 游戏实现必须保持泛化

允许用：

- DNF
- 红警2
- Toy Game
- Desktop Demo

作为真实验收环境。

但 Runtime 里不能出现：

- DNF 专用分支
- 红警专用 Runner
- 商人专用执行器
- 吃药专用模块
- 深渊专用 Runtime
- 固定游戏坐标逻辑

具体游戏应由：

**Project  
+ Blueprint  
+ Capability  
+ Observer  
+ ControlProfile  
+ Game resources  
+ Memory**

表达。

核心 Runtime 不认识游戏名。

---

# 18. 最终 C 端体验

普通用户不需要理解：

- RuntimePlan
- NodeSpec
- PortSpec
- InputOwnership
- ObserverProfile
- OutputTransport
- ExecutionContextCompatibility

这些应该成为内部技术概念。

最终用户体验更应该是：

### 第一次

> Koyori，我想让你帮我刷这个。

Koyori：

> “这个我还不会，我学习一下。”

进入 Guided Teaching / Brain Authoring。

用户提供必要信息。

Koyori测试。

验证成功。

> “学会了。”

### 下一次

用户：

> “去刷吧。”

Koyori直接运行已学能力。

---

# 19. 最终成熟形态示例

用户晚上回家。

Koyori 已经运行。

用户：

> “打一把红警？”

Koyori：

> “好。”

两个人进入 2v2。

用户一个国家。

Koyori一个国家。

Koyori拥有自己完整的：

- 视觉
- 状态
- 操作
- 战略
- Learned Skills

一起完成一局。

之后用户：

> “我去洗澡，你帮我刷一下 DNF。”

Koyori切换 DNF Project。

读取当前角色和疲劳。

使用已经学会的能力：

- 选角色
- 取材料
- 进深渊
- 跑图
- 识别事件
- 退出
- 换角色

期间 GPU 温度异常。

Body Health 检测到。

Koyori降低 Brain 使用并进行 cooldown。

用户回来。

Koyori：

> “刷完三个角色了。第四个角色打到一半显存温度太高，我停下来了。”

第二天手机上继续聊天。

她仍然记得：

> 昨天晚上一起打过红警，也记得 DNF 为什么中途停止。

这就是最终 Koyori。

---

# 20. Codex 判断任何新功能时的最高优先级

任何代码修改都应该问：

> **这项修改是否让 Koyori 更接近一个能够长期陪伴用户、拥有真实 PC 身体、能够学习并长期保留能力、最终成为真正 Player 2 的数字角色？**

如果答案是否定的，而且只是让 Koyori：

- 更像通用 Agent Framework
- 多一套 Runner
- 多一个任务专用 Script
- 多一个只为 Demo 服务的 Shortcut
- 多一个无法沉淀成产品能力的临时入口

那么原则上不应该进入主线。

---

# 最终产品公式

**Koyori =**

长期角色身份  
+ Persistent Memory  
+ Resident Lifecycle  
+ Real PC Body  
+ Unified Perception  
+ Canonical Action Authority  
+ Project System  
+ Verified Learned Capabilities  
+ Replaceable Brain  
+ Player 2  
+ Player 1 Delegation  
+ Cross-device Continuity  
+ Honeycomb Skill Sharing  
+ Desktop Pet / Character Presentation

而不是：

**Koyori = 一个更大的 Agent Framework。**

最终目标：

> **让 Koyori 成为真正“住在电脑里”的第二个玩家。**

她可以被更聪明的大脑教会新的事情。

但教会以后，

**这些能力属于 Koyori。**