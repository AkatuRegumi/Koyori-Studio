# Calculator 两候选 Strategy Memory 验收

这是普通、可保存的 Blueprint v2：既有 WGC/FrameBus → RapidOCR →
Evidence Resolution → SceneState → Candidate/Arbiter → SemanticAction →
效果验证 → 终态 CAS。没有 Calculator 专用执行器或第二 Runner。
隔离 I/O focused 不等于 Windows Live 通过；实际资格见现有 S1 学习清单。

## 启动与准备

从仓库根目录双击 `run_s1_calculator_strategy_learning_keep_open.bat`。
它只打开真实计算器、普通 Koyori UI 和现有 Resident，不运行蓝图或授权输入。
默认独立 session 为 `runs/s1-calculator-live`；不要改用 Arena session。
本轮预检已经打开过 UI；首次实测前关闭旧 Koyori UI，执行本入口的 `stop`，
再双击启动，确保加载最终源码。保持同一 session，不删除任何记忆。

在 Koyori 普通 UI 打开本目录的
`calculator_strategy_learning.blueprint_v2.json`（启动器已打开时无需重复），
通过 **运行 → 绑定窗口** 选择当前 **计算器**，不要选择 Koyori。
绑定对象重启后需重新选择当前窗口，不能沿用旧 HWND。

保持本机预检使用的标准模式和窗口大小。当前资源明确绑定
`计算器` / `ApplicationFrameWindow` / `ApplicationFrameHost.exe`，
OCR 区域是当前窗口客户区中的显示区域，不是输入坐标或生产逻辑分支。
其他系统语言/应用版本应通过普通资源编辑与窗口绑定确认，不自动猜测目标。

**暂时保持“输入实测”关闭。** 用户先手工确认计算器的可编辑输入行为：
输入 `12`，Backspace 应得到 `1`，Escape 应得到 `0`；随后重新输入 `12`，
不要按等号。已结算的结果、历史列表中的 `12` 不算初始状态。
这些是用户手工准备，不由启动器或 Koyori 自动发送。

2026-11-06 已通过本机只读 WGC → RapidOCR → SceneState 核对 `12`、`1`、`0`；
用户手工确认 Backspace / Escape 行为。静态 Calculator 与独立静态文本窗口均能
取得真正的新 SDK 样本。原始记录在 `runs/s1-calculator-preflight-20261106-5c3e/`。
这只证明采集/OCR 条件；首次 Live 仍须由正式执行链核验 Before 与输入后的因果 After。
采集失败或缺失文本保持 UNKNOWN；不得用旧帧、延长 TTL 或自动输入刷新画面。

## 每次明确授权一次运行

每轮开始前，用户手工恢复可编辑 `12`。真实 OCR 值位于
`text.display.value`；两个候选均由该实际初始值生成。

1. 空的独立记忆：删除末位策略 utility 50，高于清除策略 40。
   用户确认当前目标，明确开启“输入实测”，点击一次 **▶ 运行**。
   预期 Backspace 一次，真实 After 为 `1`；只有正式因果 REJECTED、释放确认
   和终态 CAS 成功，才可记录负面经验并令 revision `0→1`。
2. 完成后关闭“输入实测”，手工恢复可编辑 `12`，再独立授权一次运行。
   负面经验应使删除末位 `50−25=25`，清除 40 自然胜出。
   预期 Escape 一次、After 为 `0`，VERIFIED 且终态 CAS 后 revision `1→2`。
3. 完整关闭 Koyori UI，然后在同一 session 执行现有 Resident 的 stop/start，
   不删除或另建记忆。重新打开后绑定当前窗口、手工准备 `12`，独立授权第三次。
   记录新的 Resident PID/epoch、恢复的 revision 2 和实际候选评分；策略不能被强制指定。

启动器的重复使用方式：

```bat
run_s1_calculator_strategy_learning_keep_open.bat status
run_s1_calculator_strategy_learning_keep_open.bat stop
run_s1_calculator_strategy_learning_keep_open.bat start
```

同一完整实验始终复用同一路径。独立 Strategy Memory 是
`runs/s1-calculator-live/data/strategy_memory/verified_strategy_memory_v1.json`；
`memory_scope_id=saved_blueprint:s1_calculator_digit_clear:v1`，
`strategy_set_revision=calculator-digit-clear-strategies:v1`。
不读取或迁移 Arena 的 FARM/HARVEST 经验。

## 验收事实

每次保留普通 UI Debug Center 和 `reports/canonical_runs/<Run ID>/` 中的原始
Run/dispatch、strategy、snapshot revision/hash、base/memory/effective utility、
Before/After、Effect Verdict、InputReceipt、Terminal Cleanup 与 Repository CAS。
流程 completed 本身不代表效果 VERIFIED；task failed 也不等于 verified_failure。

UNKNOWN、取消、未确认输入释放、身份/代次变化或 CAS 冲突均不得增加 verified episode。
如已发出动作但观察失败，保留该动作与原始错误，不自动重发。
Player-1 接管仍有效；实际取消原因和设备来源以原始事件为准。
任何与预期不同的结果都保留原件并停止，不重置仓库或按预期补写回执。

## Esc 无效的一次鉴别（不学习）

`run_6095b0b9ca4f` 已执行 Esc，但真实 After 仍为 12。现有回执不能证明
Calculator 收到或消费了该键；手工 Esc 有效，原因仍待鉴别。revision 2 保留。
当前两条失败经验会令原学习蓝图变为 Backspace 25 > Escape 15，不要重跑它来测 Esc。

在同一 Calculator session 的普通 UI 打开本目录
`esc_delivery_diagnostic.blueprint_v2.json`。它复用原捕获、OCR、输入政策和正式
Executor，仅声明一次 Esc，移除了策略经验上下文和全部 Memory 提交节点。
不修改原学习蓝图、评分或既有记忆，不代表策略选择/学习毕业。

准备后只做以下一次授权实验：

1. 保持“输入实测”关闭，绑定当前计算器；在顶部 **⌨** 确认运行、停止与取消热键
   为有效的系统全局注册。默认运行是 **Ctrl+Alt+F9**，以菜单实际配置为准。
   留在编辑 / Blueprint Workbench 工作区，关闭独立运行监视器；运行工作区会在
   启动时激活监视器，影响本次“计算器始终前台”的鉴别条件。
2. 用户明确授权这一次诊断后开启“输入实测”，到计算器内手工准备可编辑 `12`，
   保持计算器前台，按一次并完全松开全局运行热键；不要点击 Koyori 的运行按钮。
3. 结束后关闭“输入实测”，保存新 Run。确认只派发 Esc 一次、释放已确认、
   `foreground_activation.activation_skipped_already_foreground=true`，并核对真实 OCR
   Before/After。无论 12→0、12→12 或 UNKNOWN，记忆 revision 2 都不得变化。

如果激活确实跳过且 Esc 生效，支持继续缩小到原来的激活/焦点交接，但单个样本
还不能证明具体消费机制；如果仍无效，则不能仅归因于激活切换。若热键未注册、
发生接管取消或目标未保持前台，保留原件并停止，不自动重试。该入口随后已由
`run_2b299f5c0047` 确认前台条件下 12→0；点击运行的焦点交接问题仍未签为修复。

## Foreground retest：当前 Round 3 重启复用验收

2026-11-07 已核验前台 Esc 诊断 `run_2b299f5c0047` 的真实 12→0、正常释放和零记忆提交。
本轮时效修复完成声明 OCR 区域的模型执行准备后才采集真实帧；不是延长 TTL。
准备时间仍需约数秒，不代表整个 Run 加快。真正过期的观察继续被拒绝。

Round 2 已由 `run_efd53ae57a70` 完成：读取 revision 1，Escape 40 > Backspace 25，
真实 12→0，VERIFIED，CAS 1→2、持久化与释放确认。不要重新执行已成功的 Round 2。
当前 Round 3 使用 **`runs/s1-calculator-foreground-retest`，revision 2 / episodes 2**。
不要用默认的旧 `runs/s1-calculator-live` 替代；它虽也为 revision 2，但包含不同经验。
关闭旧 Koyori UI，按原先已通过的权限方式使用同一路径 stop/start 加载新源码：

```bat
run_s1_calculator_strategy_learning_keep_open.bat stop runs\s1-calculator-foreground-retest
run_s1_calculator_strategy_learning_keep_open.bat start runs\s1-calculator-foreground-retest
```

打开原 `calculator_strategy_learning.blueprint_v2.json`，绑定当前计算器，保持编辑 /
Blueprint Workbench 与有效的全局热键。先核对 Resident PID/host_epoch 已改变、
仍恢复同一绝对路径的 revision 2，且旧 Qt Host 已退出；仅再次点击运行不算重启。
用户明确授权一次后，手工准备可编辑 12，
保持计算器前台，以运行热键启动一次并完全松开，结束后关闭“输入实测”。
应先看到恢复的经验使两个新鲜候选 Backspace 25、Escape 65，自然选择 Escape；
只有真实因果 After=0、释放确认和 Terminal CAS 全部成立，才可形成该 session 的 2→3。
Round 3 尚未执行。修复后首次 `run_fda0571e4b71` 是 before-action 无新 WGC 帧的
安全拒绝，零输入/零经验，记忆保持 1；随后成功 Run 才提交至 2。
更早的 `run_269317e3de90` 是候选前过期、零派发，两者都不是 Esc 策略执行失败。
如结果不同，保留原件并停止，不自动重复输入。
