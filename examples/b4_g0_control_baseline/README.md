# B4-G0：现有 Canonical Runner 输入基线

这些是普通 Saved Blueprint v2，默认干运行。没有新 Runner、Controller、模型调用、策略记忆提交或自动重试。
当前资格：G0.3 Windows已匹配100/100次但未达20Hz；G0.5已有原语粒度对照 SOURCE / FOCUSED / 隔离Backend Recording，**KeyPress Windows READY/PENDING，G0高频未签收**。游戏效果UNKNOWN。

## 普通 Windows 用户入口

1. 双击仓库 `tools/run_b4_g0_windows_keep_open.bat`。它只打开被动接收窗口和原 Koyori Home，不运行蓝图或授权输入。不要同时开两个同名接收窗口。
2. Home → **Blueprint Studio**，保持“输入实测”关闭，打开本目录的一个蓝图。先用普通运行入口干运行；检查终态和清理。接收窗口应没有对应自动按键。
3. 如果用户明确授权本次隔离实测：在接收窗口选择同名样本，点“新样本”；在 Workbench 打开同名蓝图并开启原“输入实测”。确认目标是 **Koyori B4-G0 Input Receiver**，不是游戏或私人编辑器。Saved WindowBinding 按精确标题解析并在本次 Run 锁定 HWND；不要修改内部 JSON 或复用旧 HWND。
4. 保持接收窗口前台、未遮挡且未最小化，用 Workbench 已注册的原全局运行热键运行**一次**。不要移动鼠标或人工输入；真实接管保护仍生效。没有注册成功的热键时，不开始实测。
5. 结束后关闭“输入实测”，在接收窗口点“保存接收记录”。每次生成独立 `runs/b4-g0-windows/<时间-唯一ID>/receiver.json`，不覆盖旧记录。同步保留普通 Workbench 的 Run ID、原回执、InputOwnership、释放及 RunControl 事件。不要自动重跑失败样本。

先做 A/B 即可获得频率证据。其余样本也是各自独立授权、一次运行，不需复制 CLI 命令：

| 样本 | 正式动作与预期接收内容 | SOURCE / 编译 | FOCUSED / Recording执行、清理 | Windows REAL |
|---|---|---|---|---|
| `tap_10hz.blueprint_v2.json` | Q Down → 等待 10ms → Q Up → 等待 90ms，目标100次；预算可能先到 | PASS | G0.4完整历史100/100；5.509Hz | 旧性能未通过；修后PENDING |
| `tap_20hz.blueprint_v2.json` | 同上，Gap 40ms，目标100次；预算可能先到 | PASS | G0.4完整历史100/100；7.822Hz | G0.3完整100/100、6.315Hz；G0.4待复验 |
| `tap_20hz_key_press.blueprint_v2.json` | 现有KeyPress Q（10ms）→ Wait 40ms，目标100次 | PASS | 生产Backend+隔离native调用完整100/100；见G0.5 | PENDING；一个正式派发含Down/Up |
| `hold.blueprint_v2.json` | D Down → 等待 200ms → D Up | PASS | PASS | PENDING |
| `move_action.blueprint_v2.json` | D 保持期间 Q Down/Up，再释放 D | PASS | PASS | PENDING |
| `mouse.blueprint_v2.json` | 左键 Click（10ms），再 Down → 等待 100ms → Up | PASS | PASS | PENDING |
| `keyboard_mouse.blueprint_v2.json` | Q 保持期间左键 Down → 等待 100ms → Up，再释放 Q | PASS | PASS | PENDING |
| `stop_cancel.blueprint_v2.json` | D 保持期间循环 Q Tap；活动期间用原 Stop/Cancel 热键，分别独立运行，检查停止后只有必要释放，没有后续 Down | PASS | Stop / Cancel均PASS | PENDING |
| `terminal_failure.blueprint_v2.json` | Q + 左键保持时进入原 `core.fail`，预期 FAILED，并释放两者；不是效果失败学习 | PASS | 显式失败 / backend异常释放PASS | PENDING |

鼠标目标 `(160,160)` 是样例中可编辑的 `target.point / window_client` 参数，位于接收窗口空白区域；不是产品内固定坐标分支。每次鼠标输入前重建合法 ActionTarget，保留原 2500ms target age。没有 Capture/SceneState/Verifier，本组只能报告输入与清理，**效果保持 UNKNOWN**。

## 如何读取结果

- Tap 显式使用 Down/Wait/Up，避免把 dry-run 不模拟的 backend press duration 当作真实持续时间。每组 100 Tap = 200 次服务派发。
- 接收窗口保存原 WM_KEYDOWN/UP、鼠标 Down/Up、焦点事件及 `perf_counter_ns`，自动重复与独立 Down 分开。计时范围是接收进程 `nativeEvent` 收到消息；不证明硬件产生时刻或游戏接受了动作。
- 接收报告按 Q 独立 Down 统计实际间隔及 P50/P95/P99，保留原事件与有符号 jitter。手工热键、焦点事件也原样保存，不冒充模型/Runner 证据。少于 100 次只表示接收数量差异，必须结合 Canonical 拒绝/取消/失败原因判断，不能直接宣称 OS 漏发。
- Stop/Cancel 的请求时刻及发起者以原 RunControl 为准；释放事实以正式 InputReceipt/terminal cleanup 为准。接收窗口不接管 Stop、不补造释放回执。
- `max_actions_per_second=64` 是政策上限，不是性能结果；没有预设的产品抖动容忍值，因此不授予“稳定 10/20Hz”资格。
- **Run completed不等于完成100 Tap**：原cycle gate到25秒elapsed预算也可completed；样例终点日志现明确提示核对计数。接收报告新增`sample_count_complete`，只有100对Down/Up才为true；还须核对Canonical确实派发100 Tap。计数不足先查预算/取消/拒绝，不称Windows丢键。不改变Runner预算语义，也不增加计数节点的热路径负担。

## 2026-11-12 G0.5：已有KeyPress粒度对照，裁决C（两者并存）

新样例`tap_20hz_key_press.blueprint_v2.json`由原Saved Blueprint v2模型/Serializer保存、标准Validator/Compiler验证，独立持久project_uid。复用A全部WindowBinding、Policy和OutputTransport（值逐项相等）；Q、10ms hold、40ms gap、100次、25秒gate、30秒timeout、500 actions/64 actions每秒/8 burst全部不变。只将Down/Wait/Up三个执行节点合为现有KeyPress，不手造RuntimePlan，不改原A。B07 `examples/b07_dnf_role_abyss_graduation/DeepAbyssRun.blueprint_v2.json::run_tap`已用同一`input.key_press(right,.03)`，这里只复用已有能力，不新增游戏逻辑。

### 正式语义与适用边界

- NodeSpec `input.key_press.duration`为秒、默认0、声明min=0且未声明max；Compiler保留`.01`。当前OutputTransport和原Policy已允许`key_press`，无需新增权限声明。原WindowBinding/精确前台检查、InputOwnership、Final Admission与PAUSE覆盖继续执行；本样例本来没有SceneState/target-bound效果证明，不冒充已验证游戏效果。
- 当前选定`bound_foreground_pyautogui`对正duration执行Down → **Backend time.sleep** → finally Up。它不经过RunControl cooperative sleep；Stop/Cancel/Player1接管可被原Owner接收，但不能在此sleep中抢占，须待Up及原节点边界才终结。长duration不能用Run Timeout当成后台sleep的强制中断保证。duration=0走普通press，其他Backend的具体实现独立看各自Owner，不隐式切换。
- 正常Up确认进入`key_press_release`；hold异常仍尝试finally Up，Run失败但可确认释放。Up失败或Down调用返回不确定时，保留原失败/释放未知、终态清理和后续隔离；逻辑Ownership clean不等于物理释放，不添加自动KeyUp重试或伪造释放。保持中失去前台仍尝试释放，后续Press须重新过原资格并可拒绝，不自动重绑/重发。
- A/B派发单位不同：A为200条正式InputResult，B为100条，每条内含Down/Up；两者隔离native端均记录200次调用。原Policy每个正式动作消耗一个budget/rate单位，因此B的单位是一次完整Tap，不将相同数值上限解释为相同底层消息上限。本目标都低于预算，无速率拒绝。

### 完整历史对照（不是Windows REAL）

原2,265,260 bytes/18条历史副本，沿用G0.2/G0.4完整负载。运行原Application/Compiler/唯一Runner/Services/**生产PyAutoGUI Backend与真实time.sleep**，只替换OS调用端口和窗口/权限探测为隔离记录；没有simulate_dispatch、假InputResult、假终态或省略hold。Fixture的逻辑real_input/批准字段仅用于测试正式准入，不是用户Live授权；实际OS输入为零。普通dry_run Backend不等待KeyPress duration，故不采用其更快数字作为公平性能证据，也不修改它迎合基准。

| 初测隔离native端 | A Down/Wait/Up | B KeyPress(duration) |
|---|---:|---:|
| 完成Tap / 底层Down-Up调用 | 100 / 200 | 100 / 200 |
| 正式输入回执 / 节点访问 | 200 / 503 | 100 / 303 |
| 同步Journal事务 | 1007（稳态10/Tap） | 607（稳态6/Tap） |
| 实际频率 | 7.058Hz | 9.988Hz |
| Down间隔P50/P95/P99 ms | 140.145/156.529/167.324 | 97.584/110.389/118.704 |
| 记录端Down→Up P50/P95/P99 ms | 47.907/52.783/63.804 | 10.305/10.506/10.517 |
| 每事件Journal P50/P95/P99 ms | 6.673/8.454/12.349 | 6.658/8.005/9.336 |
| DB初始→终态 bytes | 1,069,056→1,204,224 | 1,069,056→1,155,072 |

99个Down→Down周期互斥均值分解：A/B Journal=70.531/41.521ms；独立Hold节点体=19.252/0ms；InputService（B含真实hold）=.202/10.445ms；Gap节点体=49.033/46.746ms；cycle=.251/.235ms；其余2.406/1.169ms，总141.673/100.118ms。约29.01ms收益可归于少4次节点Journal事件；其余包含不同等待/唤醒和调度成本，不把全部41.56ms都归因于事务。A的实际保持还包含Down与Up之间的持久化/节点成本，配置10ms不等于物理只保持10ms。两边post_action_pause均为0；没有借PyAutoGUI默认PAUSE、少等Hold或放宽安全提速。

初测原件`runs/pytest-g05-performance-20261112-01/test_full_history_comparison_t{0,1}/measurement.json`及各自Journal。最终完整Trace/RunControl/Command回执另存`runs/pytest-g05-final-20261112-02/`：复采A=7.063Hz、B=9.225Hz，间隔P50/P95/P99=139.935/152.655/158.393与108.363/115.830/127.088ms；Hold P50=46.547/10.340ms，事务仍1007/607。不覆盖初测或只挑较高数字承诺性能。所有计时是本机隔离样本，不是硬实时上界、Windows接收或游戏接受证明。

### Stop/Cancel与异常结论

保持开始后分别通过原Canonical command请求Stop和Cancel。初测10ms A释放延迟Stop/Cancel=.318/.347ms，B=10.266/10.146ms；200ms A=.456/.314ms，B=200.246/200.448ms。B的200ms原Player1物理活动回调取消样本约200.260ms才Up；都只有必要Up，没有后续Down，原终态与释放可追溯。这是隔离native端样本，不是Windows延迟上限。前台变化、hold异常、Up失败、Down返回不确定均走原失败/清理/隔离语义，没有修产品核心来使测试变绿。

**裁决C：两者并存。** KeyPress可作为短Tap的较低节点成本候选；持续保持、多键组合及要求保持中快速中断的动作继续用独立Down/Wait/Up。B仍约10Hz，不代表20Hz达标；尤其不能推广为通用高速长按默认实现。没有新增ActionSegment Controller的证据/授权，现有Journal逐事件Durability不变，减少的是标准原语组合节点数。

### 普通Windows用户最小验证

1. 正常重开产品/原被动接收器（仍可用`tools/run_b4_g0_windows_keep_open.bat`），选择`tap_20hz_key_press`并点“新样本”。
2. 普通Blueprint Studio打开`<path-to-koyori>\examples\b4_g0_control_baseline\tap_20hz_key_press.blueprint_v2.json`。默认输入实测关闭；普通干运行只验证流程，不验证10ms Backend保持或公平频率。无需编辑JSON、另建Project或手工填资源ID。
3. 确认目标是原隔离Receiver、前台且未最小化；为这次运行独立开启原“输入实测”，使用已注册的原运行热键**一次**。不移动鼠标/人工按键制造接管；结束后关闭输入实测，保存新receiver.json与Canonical Run ID，不自动重复。
4. 接收器现显示100个独立Down/对应Up、配对Hold与间隔P50/P95/P99、自动重复、未配对和保持中失焦计数，保留完整原事件。Down→Up是接收窗口消息投递间隔，不是硬件精确保持；失焦/漏配对不能补造Hold。再与正式100条KeyPress回执、Up确认、Run/cleanup/release核对。

Windows KeyPress保持/频率/Stop和游戏效果均PENDING/UNKNOWN；收到100对也不等于游戏接受。本轮未发送真实键鼠或调用模型。G1配置可独立推进，G2/G3仍需性能/效果及既有策略证据；S4/P0、完整冷启动与B1–B3资格不变。

## 2026-11-12 G0.4历史：同步边界不变，连接复用与相对等待时钟修复

**G0.3原件核账成立，但高频未达标。** `runs/b4-g0-windows/20261112-083929-c439ffd6/receiver.json` SHA256=`30bc4327dc7b1d6a48f541569d3d02f390000bcd4f15154164fdb5cac7c22c96`，唯一匹配`run_fcafb72c5a6a`的`runs/latest/canonical_runs/.../canonical_run_evidence.json`（SHA256=`e3f7cf0e46f52e158631883eee94635161ae3b32d6791be4f05cfb4ebbb831c3`）。蓝图SHA=`1cd88678648e8bdc18bc134e5a8bebb35505dc59b4b23c2158b6b4a3bfede302`、HWND=4131368、200条完整InputReceipt按顺序与100对Q Down/Up一致，均实际输入成功。QPC接收与coarse issue anchor的读数差20.741–40.027ms，仅用于原件关联，不解释成精确输入延迟。正式Compiler/唯一Runner、completed、cleanup/release成立，Effect保持UNVERIFIED；不是游戏效果证据。

Windows接收6.315435Hz、间隔P50/P95/P99=145.965/216.122/231.629ms；原Run耗时17281ms。后端中位数0.492ms，首个Down冷初始化368.064ms。相邻节点tick时间差P50：cycle15、Down17、Hold32、Up17、Gap63ms，包含Journal/流转，不能当纯节点耗时或把独立中位数相加作精确分解。原internal stage telemetry关闭，只有3个产品事件、0个外部Runner事件、1008个保留审计事件；Windows纯Journal/Wait/Qt耗时仍UNKNOWN。原RunControl timeout=0，输入政策预算30000ms、cycle预算25000ms；不把它写成实际启用了30秒全局timeout。下列前后测量均显式使用原Saved配置的30000ms Run timeout，并保留25000ms gate，不据此外推原Live。

### Gate A/B：完整负载分解与Durability裁决

复用G0.2同一2,265,260 bytes/18条历史原副本，不降低保留数。旧Owner以`d54895b4` Git blob内存加载；原两份Saved Blueprint逐字未改。正式Application/Compiler/唯一Runner/Services、隔离Window、真实dry_run InputService；只在测试中记录边界QPC，不增加产品追踪系统。下表是99个完整Down→Down周期的互斥分段均值，**不是旧Windows细分**：

| 20Hz Recording ms/周期 | d54895b4 | G0.4 |
|---|---:|---:|
| Node Enter Journal（5次） | 38.021 | 36.988 |
| Node Exit Journal（5次） | 39.933 | 37.207 |
| Hold实际Wait（配置10ms） | 14.769 | 10.275 |
| Gap实际Wait（配置40ms） | 44.242 | 40.252 |
| Bounded Cycle节点体 | .283 | .305 |
| Down/Up InputService合计 | .104 | .109 |
| 剩余Runner/Services/边切换/投影 | 2.763 | 2.703 |
| 总周期 | 140.115 | 127.838 |

两版均503次节点访问、1007次Journal事务（run_compiled一次，加每节点enter/exit），稳态每Tap10次。S2公共恢复结果不是“某个固定fsync次数”，但当前`record_execution_evidence`的成功返回及Runner同步sink承诺：enter先于本节点执行、exit/Dispatch/Controller证据先于进一步执行，写失败必须传播，不能只在终态补齐。把exit延迟到下一个enter会改变该可观察持久化边界，本轮没有依据授权这样做。输入前admit/may_have_real_input、原终态释放、ABORTED_HOST_RESTART及不恢复授权继续按G0.2 Invariant表；普通计算/Wait节点与动作节点均保留，不将审计事实当冗余删除。没有合并或减少事务，没有改变S2 Durability。

### 最小通用修复与剩余成本

- 原Repository只复用**活动Run的SQLite连接**，由同一RLock串行保护，允许原Worker与清理线程交接；每事件仍BEGIN IMMEDIATE/DELETE/EXTRA/同步COMMIT，下一连接可立即读到revision。终态、Host Epoch切换及确认shutdown关闭连接；独立read/snapshot无保留连接，不产生进程内事实副本或后台Writer。
- 本机120事件全历史存储比较，DELETE每事件新连接P50=7.341ms，复用=6.573ms；TRUNCATE新/复用=9.088/7.688ms，PERSIST=12.685/7.305ms，均未证明优于所选方案，未切换模式。WAL也未采用：当前标准库SQLite3.43.1处于官方披露的[WAL-reset相关版本范围](https://www.sqlite.org/wal.html#the_wal_reset_bug)，不为本任务升级全局环境或增加兼容/检查点调度层。同步等级始终EXTRA。
- 原RunControl仅将**本次相对Wait的截止时刻/剩余量**改为perf_counter（本机QPC）；原time.monotonic全局deadline/时间身份域不动，Condition.wait上限50ms、通知唤醒、pause/Stop/Cancel、sleep_pump和core.wait最小持续语义均保留。离线粗时钟复现：10ms等待原来可重复两次直到15.625ms tick推进；新实现一次等待，未忙等、提前返回、提高系统时钟分辨率或改Wait参数。

| 完整历史产品Recording | Tap/派发 | Hz | Down间隔P50/P95/P99 ms |
|---|---|---:|---|
| d54895b4 10Hz | 100/200 | 5.311 | 185.618/200.714/220.364 |
| G0.4 10Hz | 100/200 | 5.509 | 178.746/208.031/219.296 |
| d54895b4 20Hz | 100/200 | 7.137 | 139.320/161.422/171.015 |
| 只复用连接20Hz | 100/200 | 7.298 | 137.807/147.423/155.990 |
| 只修相对时钟20Hz | 100/200 | 7.553 | 131.310/143.567/156.030 |
| G0.4 20Hz | 100/200 | 7.822 | 127.057/133.735/149.926 |

20Hz事件P50/P95/P99=7.364/9.185/13.035→7.095/8.366/9.762ms，事务数仍1007。逐事件SQL读/写/commit、CPU/逻辑I/O、文件增长、节点体及Condition请求/实际唤醒原件在`runs/pytest-g04-{before,after}-20261112-01/*/measurement.json`；2+4项产品测量通过。另为补录字节增长复测20Hz两组（`runs/pytest-g04-growth-20261112-01`）：相同历史迁移后1,069,056→1,204,224 bytes，均增长135,168 bytes、503步/1007事务，逻辑写入P50均41,524 bytes/事件，没有通过少存事实优化；此组6.834→7.090Hz，不能只挑较好一组承诺吞吐。模式比较及只读Windows关联位于`runs/b4-g04-20261112-01/`。各组均cleanup/release确认、无物理输入、Effect UNKNOWN；不混合前后单次分布宣称统计上界。

**收益有限且20Hz仍BLOCKED**：每Tap约74.19ms仍在原同步Journal提交，不能把它归为输入后端或纯调度成本。没有允许丢失/延后证据的契约依据，亦未找到可在当前环境无额外代价等价消除此成本的模式。本轮只签收已验证的连接/Wait修复，不宣布高频恢复。需要独立的持久化边界裁决才能进一步减少同步次数；仅换新Action Segment Controller不能解决这个约束，本轮没有新建理由。

用户复验：正常退出并重开Home/Workbench/Resident加载代码，使用原被动接收器和原tap样例，普通UI/热键每次单独授权一次，保存独立receiver及Run。不修改原Journal/蓝图、提高预算或自动重试。G1可独立推进；G2高速执行/优化仍需性能及真实效果证据，G3不毕业。S4/P0与完整Windows冷启动资格不变，游戏效果UNKNOWN。

## 2026-11-12 G0.2历史：单一Journal事务存储，逐事件同步持久化

根因在原`ResidentRunJournalRepository.record_execution_evidence`，不是输入后端。采用Python标准库SQLite，在**原配置路径**内保存唯一事务数据库，按Run/节点分行；节点查询索引包含`run_id/tick/node/ordinal`，避免首条匹配排序导致Run前缀扫描。每事件`BEGIN IMMEDIATE`、更新节点和revision、同步COMMIT后才返回。没有后台队列、缓存权威、双写或第二执行路径；原OS单writer锁/epoch不变，Runner及Blueprint参数未改。

方案比较：JSONL需在本Owner额外实现尾部完整性、重放及快照发布；完整快照加缓存仍重复写历史。选择已安装SQLite 3.43.1的单一事务结构，复用其rollback recovery；`journal_mode=DELETE`、`synchronous=EXTRA`保留同步提交，SQLite内部rollback文件不是第二业务Journal。参见[SQLite atomic commit](https://www.sqlite.org/atomiccommit.html)及[synchronous契约](https://www.sqlite.org/pragma.html#pragma_synchronous)。不宣称已验证硬断电或故障硬盘。

### S2 Durability Invariants（源码及原S2测试，不新增权限）

| 边界 | 必须保留的同步事实与恢复结果 |
|---|---|
| Host Epoch / Run admitted | 写入epoch、Run ID、来源和may_have_real_input后才推进；不恢复旧授权、InputOwnership或FrameLease |
| run_compiled | 保存标准编译身份与步骤定义；不授权第二Runner |
| node_enter / node_exit | enter在该节点执行前、exit在后续节点前提交；退出与execution_returned原语义不变 |
| dispatch / effect证据 | 原节点回调同步提交原Dispatch/Verifier事实，不把写盘成功当物理释放或效果VERIFIED |
| terminal / release | 保存原Canonical Receipt、cleanup_complete和terminal_input_release_confirmed；释放事实仍来自原清理Owner |
| 未终结Run重启 | ABORTED_HOST_RESTART；may_have_real_input且未确认释放时HOST_RESTART_INPUT_SAFETY_UNCERTAIN；不重放动作 |
| 写入失败 | 传播到原Canonical失败与终态清理；不执行下一动作，不吞错或补成功；隔离状态仍由原Owner决定 |

`read/snapshot/task_continuity`保持原v0.1逻辑结构；读取旧JSON不升级。首次实际写入前，将原始字节同步备份为`<原文件名>.legacy-<唯一ID>.json`，在同目录构建并提交临时SQLite、逐值核对完整逻辑内容，再原子发布到**同一路径**。失败/进程中断时保留原件及临时证据，读取不自动选择备份或半成品，不双写。历史/未知字段、revision、active_run、安全阻断均保留，仍应用原history_retention=64。Epoch、终态等低频方法继续完整快照事务，未宣称全部操作恒定成本。

**加载要求**：路径虽仍以`.json`结尾，新写入后实际为SQLite；只能经原Repository读写。用户下一次验收前须正常关闭并重开Home/Workbench/Resident，避免旧JSON-only进程与新版本混用。本轮没有升级用户原Journal，只处理隔离副本；不手工编辑数据库或恢复旧授权。

### 同环境真实历史与增长测量（不是Windows输入）

原始副本`runs/b4-g02-20261112-01/legacy-source.json`完整2,265,260 bytes、18条历史，SHA256=`2f4690a0c25d5c450e4d09dad0318d54ed3fab35a34c9ed3fd2dc78333a30c4a`；与上一轮source hash及用户原Journal相同。没有清空、降retention或删历史。旧b11ce421源码由Git blob在内存中重放；新Owner在独立路径比较。旧实现正常紧凑编码后约1.01MB，不将原缩进体积当作每事件实际写入量。

| 存储夹具 | 事件数 | 每事件P50 / P95 / P99 ms | 读取/写入字节P50 |
|---|---:|---|---|
| b11ce421空历史 | 100 | 6.029 / 7.063 / 9.294 | 4,992 / 5,069 |
| G0.2空历史 | 1000 | 7.001 / 12.014 / 14.966 | 45,172 / 41,524 |
| b11ce421完整历史 | 100 | 26.202 / 45.475 / 46.326 | 1,016,370 / 1,016,447 |
| G0.2完整历史 | 1000 | 7.193 / 11.390 / 18.425 | 49,268 / 41,524 |

字节为`GetProcessIoCounters`进程逻辑传输量，含数据库和rollback I/O，**不是物理设备写入量**。完整历史新实现读/写P95=49,268/50,126、P99=57,460/66,124 bytes。Python解析/编码P50从5.753/9.033ms降至0.0047/0.0090ms；新SQL读/写与控制/commit同步P50为0.0423/0.4968/5.8271ms（旧Python fsync P50=2.440ms，其他读写开销在总计内）。原件含逐事件各阶段P50/P95/P99、CPU和I/O。thread CPU为Windows粗粒度计数，不从大量0值推断零CPU。空历史有固定事务开销，未宣称所有小文件都加速。

增长测试新Owner前/后100事件：空历史P50=6.971/6.984ms，完整历史7.126/7.219ms；完整历史两段读取P50=45,172/49,268 bytes，仅增加一个4KiB页，不再扫描全部Steps。粗粒度thread CPU折算每事件均值，完整历史21.406→1.328ms、空历史0.469→1.406ms；只用于本组工作量比较，不解释成精确单事件CPU延迟。P95/P99仍有存储抖动，不承诺硬实时上界。

| 原样正式Blueprint / 隔离窗口 / 正式dry_run | Tap/派发 | 实际Hz | 间隔P50 / P95 / P99 ms |
|---|---|---:|---|
| 空历史10Hz | 100 / 200 | 5.283 | 186.651 / 207.036 / 218.389 |
| 空历史20Hz | 100 / 200 | 7.034 | 140.156 / 159.601 / 172.031 |
| 完整历史10Hz | 100 / 200 | 5.319 | 186.571 / 202.049 / 206.915 |
| 完整历史20Hz | 100 / 200 | 6.889 | 140.555 / 179.182 / 195.920 |

原Wait/图/25秒gate/30秒timeout逐字未改，四组均completed、唯一Runner、cleanup/release确认；没有Windows派发或效果验证。此前同历史b11ce421仅62/70 Tap、2.459/2.764Hz；现在均100 Tap但仍低于目标。每Tap约10个同步事件，commit固定成本仍重要；原相对Wait/RunControl计时约束也保留，不把剩余成本全归给Windows或另建高精度控制器。

原件：`runs/pytest-g02-performance-20261112-02/*/measurement.json`及`runs/g02-performance-20261112-02.xml`（6 passed）。存储夹具不冒充Canonical效果证据；四组产品测量经过原Saved Blueprint/Compiler/唯一Runner/Application/Services，正式Receipt随测量保存。

Crash focused实际子进程在增量写入中、commit前/后及迁移导入中/发布前/后退出；SQLite rollback/integrity及S2重启隔离通过。真实SQLite写拒绝经Canonical在首动作前失败、零派发并清理；原S2动作后证据写拒绝仍阻止后续动作。不是只测正常read/write，也没有测试真实掉电。完整回归/Guard结果见既有学习清单。

**G0.2根因修复完成；G0.3 Windows复验READY/PENDING，G0高频性能未签收。** 先正常重开所有产品进程，再按上方普通UI路线对隔离接收器单次授权，保存新Run及receiver核对100对Down/Up、频率和释放；不要自动重跑。G1可独立开发，G2/G3不因存储优化毕业；完整冷启动Windows、S4/P0原资格不变。

## 2026-11-12 G0.1历史：实机异常与局部修复

原10Hz `run_3d7f11d5c013`、20Hz `run_a137c9d6e4ba`均为14 Tap / 28次真实派发，精确HWND和逐次issue anchor与两份receiver记录吻合（约21–37ms读数差）；不是派发100次后丢86次。两次均因`bounded_elapsed_budget_completed`结束，cleanup/release成功。接收0.5304/0.5258Hz，P50=1887.874/1901.921ms。原Qt干运行`run_8d0cc9570b1f`也只有14 Tap，说明成本不只存在于真实输入后端。

根因在原`ResidentRunJournalRepository`：每个node_enter/exit同步读取、三次深复制及缩进编码整份约2.26MB历史，再fsync/原子替换。实际InputService后端中位数约0.48ms，原首个Down另有385ms冷初始化；原stage诊断未开启，不能从原件精确恢复纯Wait耗时。原件的节点总时差可见下表，包含同步Journal，不把它当纯按键耗时：

| 原Live节点总时差中位数ms | cycle | Down | Hold节点 | Up | Gap节点 |
|---|---:|---:|---:|---:|---:|
| 10Hz | 351 | 359 | 377 | 359.5 | 448 |
| 20Hz | 366 | 369 | 389.5 | 367 | 423.5 |

仅在原Journal Owner删除冗余副本、改紧凑JSON；schema、完整历史、每事件同步写入、fsync、原子替换、错误传播、跨进程锁和恢复语义保留，没有缓存权威或异步丢记录。相同真实历史副本、相同三轮Saved Blueprint的干运行复现（无cProfile计时）周期分解：

| 均值ms，2个完整间隔 | Down服务 | Hold Wait | Up服务 | Gap Wait | 同步Journal | 其他 | 周期 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 旧Owner内存重放 | .051 | 18.453 | .051 | 46.953 | 2003.079 | 1.860 | 2070.447 |
| 修复后Owner | .052 | 21.102 | .050 | 51.140 | 282.612 | 1.924 | 356.880 |

这不是修复后的Windows输入证明。**同历史负载100目标Recording仍仅62/70 Tap**，分别2.459/2.764Hz，仍到25秒预算；完整历史的同步解析/编码/落盘仍是瓶颈，未达到10/20Hz。没有删S2持久化边界、提高超时或换执行器来制造通过。上一轮100 Tap的无Journal Recording有覆盖盲区，保留历史结果但不代表普通Qt成本。

本地原件、计时、隔离副本和profile保存在`runs/b4-perf-diagnostic-20261112-01/`；不覆盖原Live。当前G0性能未通过；G1配置作者化可以独立推进，G2高速策略执行/优化不能代签。用户复验先正常关闭并重新打开Blueprint Studio加载新Owner，保留原接收窗口；仍由用户每次明确授权，不自动重复输入。

## 2026-11-11历史 Recording 测量（未启用Qt durable Journal）

证据：`runs/b4-g0-focused-20261111-01.xml`；原始计时与正式 Receipt 在
`runs/pytest-b4-g0-focused-20261111-01/test_hundred_taps_actual_servi{0,1}/measurement.json`。
环境原字段 `Windows-10-10.0.26200-SP0` / Python 3.11.7，单调 `perf_counter_ns`，隔离窗口身份、正式 dry_run InputService；无 OS 输入。

| 目标 | Tap/服务调用 | 实测 Tap Hz | Down 间隔 P50 / P95 / P99 ms | 绝对 jitter P50 / P95 / P99 ms |
|---|---|---:|---|---|
| 10Hz | 100 / 200 | 8.9153 | 109.361 / 125.394 / 140.003 | 9.361 / 25.394 / 40.003 |
| 20Hz | 100 / 200 | 15.5736 | 62.722 / 76.534 / 91.960 | 12.722 / 26.534 / 41.960 |

各有 99 个实际间隔，全部晚于目标；两组都没有服务拒绝、错误或少派发。不是稳定达到目标频率。
服务调用 P95 为 0.141ms / 0.142ms；10ms Runner hold 实测均值 15.489ms / 14.983ms，90/40ms gap 均值 93.447/45.954ms。主要时间在原 `RunControl.sleep` 的实际等待，加上节点/循环开销；相对等待不补偿累计开销。本环境该 Owner 所用 `time.monotonic` 为 GetTickCount64，声明分辨率 15.625ms；测量用 QPC 分辨率 0.0001ms，见 `runs/b4-g0-clock-20261111-01.json`。这是已定位的时钟约束，不将全部抖动唯一归因于它。没有依据把它归因于真实 PyAutoGUI 或游戏，因为本轮没有运行它们。
Stop / Cancel 后无新的 Down，记录侧释放确认分别为 0.611ms / 0.574ms；最后一次非释放派发分别在请求前 0.395ms / 0.405ms。只是这两个 Recording 样本，不是 Windows 延迟上限。组合、显式失败和注入 backend 异常均保留正确终态并清理完整。

## 架构与参数化结论

**裁决 A：继续原 Blueprint/Runner，尚无新增 ActionSegment Controller 的证据。** 有界循环、保持、组合、Stop 和异常释放均可表达且在正式链 Recording 成立；当前相对等待配方没有达到精确 10/20Hz。Windows 收到输入、真实游戏衔接和用户可接受抖动仍未测；不能据此承诺实机性能，也不因无硬实时契约而制造修复。

- 原 `NodeSpec/ParamSpec`、普通节点属性编辑、Serializer/Validator/Compiler 已可改变 Tap duration、Wait seconds、Hold（Down/Wait/Up），无需改执行链。
- 本组 duration/seconds 是编译后 `RuntimeNode.params` 静态值；这些原子节点没有任意运行时策略参数绑定端口。不能给 request 塞字典就改变当前 Saved Blueprint。
- 标准 SubBlueprint interface / `SubBlueprintInstance.parameter_overrides` 和 EBA5 已支持共享子图的有类型参数覆盖；原 Compiler 将其降低为节点参数。它是已有作者/编译入口，不是新的高频动态参数通道。已有 EBA5 focused 验证父实例变体、共享子图/兄弟不变及 Canonical 再执行。
- 顺序修改同一文件可以比较不同参数，但必须保留准确版本身份；要同时保留独立可复验候选，仍需保存不同版本/候选。可共享正式子图，保存薄父实例，避免复制整张图；不需要变体专用包装层。
- 原 Project Asset Index / CAS、Saved Blueprint UID + 文档/执行 hash、Run/Dispatch ID 可追溯参数版本。原 Episode/Strategy Memory 有 strategy_id、set revision、snapshot revision/hash 和经验证终态归因；当前原子基线没有策略候选/效果验证，不能直接学习。G2 需把确切参数变体身份接入这些已有 Owner，不能只复用一个 strategy_id 混记参数。
- 大量永久 Saved 版本会增加索引/文件与审阅成本。G2 应先有界作者/比较，保留实际验证版本；本轮没有实现批量搜索、Bandit 或新 Registry。
- 只有明确的实机场景频率/衔接需求与容忍值、目标接收时序、停止/释放证据证明现有 Owner 无法满足，且现有节点/编译/Controller 的最小修复仍不足时，才有理由讨论新 Controller。单凭固定蓝图或 policy 64Hz 不足。
