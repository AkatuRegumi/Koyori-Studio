# GTW4 — 教学候选的正式试跑与审核入库

基线：`d8c9257cd72c0c982c050a984a5c280bdd6b9450`。
分支：`feature/gtw4-gameplay-verified-skill-practice`。
状态：SOURCE / FOCUSED PASS；Windows USER-LIVE PENDING。

## 正式产品路径

现有 Gameplay 教学候选界面读取 AnnotationProjectStore 已保存教学，重新核对录像、帧／PTS、教学 revision、资源闭包和 Blueprint。用户明确另存可验证技能蓝图；其标准能力接口从观察／等待入口开始，完成端只连接后验成功。原候选及 Dataset 不被修改。

显式采用技能的只读观察配置，再明确授权本次真实输入。Desktop Shell → 现有 `gameplay_skill_verify` typed control → `VerifiedGameplaySkillBindingService.verify_teaching_candidate()` → ResidentRequestInbox → ResidentApplicationHost → CanonicalApplicationRunService → Saved Blueprint v2 Validator / Compiler → RuntimePlan → 唯一 Runner → 现有 Capture / Observer / SemanticAction / Controller / Input 服务。

试跑不生成新执行分支。Saved InputExecutionPolicy 或 SupervisedDesktopIOPolicy 与明确 OutputTransport 通过现有 `live_auto` 准入；UI 不选择 executor，不从教学文字推断按键。当前 Resident Profile、Lease、binding/window generation 与确认时不一致则拒绝；Project 存在时复证正式 Context 的 WindowTarget 资源关联。无 Project 不建立假项目，也不自动写入先前项目。

候选结构由既有 authoring materializer 复证，不能以自填 hash 把不同动作伪装成已审核绑定。当前 Resident 观察源必须是该试跑蓝图，且无额外观察层；这明确阻止含义不同的同名 SceneState 字段。只读配置操作通过既有 Resident 配置控制执行，不启动另一 Capture Producer。

标准运行终态、实际输入记录、独立 fresh 后验观察、因果证明、exact cleanup receipt 与 physical release 分别保留。Runner 完成、动作已发出或最终值为真不能代替因果验证。已经为真、未知、错误来源、取消、预算超限、物理释放未确认均不具备入库资格，也不会自动重试。

只有正式 Owner 的 terminal / postcondition evidence 重新验证通过，才能生成既有待审核技能记录。用户再次明确批准 → 同一 source-neutral ReviewedLearnedCapabilityAdmissionService → LC1 Manifest + exact Blueprint 字节与依赖包 → LearnedBehaviorLibrary 正式成员。Registry 为现有派生索引，Gameplay 已安装技能流程继续使用它。候选 hash 仅作完整性关联；进程重启后没有正式 Owner 的原证据时不能凭持久候选重建成功。

## Windows 操作

1. 从此 checkout 启动最新 Koyori / Resident；Home 明确绑定目标窗口。停止正在进行的录像。
2. Gameplay → Replay → 打开已有录像／录制段 → 攻略教学。保存三轨教学，并人工复核。
3. 创建／重开技能候选，选择已有正式资源蓝图，补齐识别、无坐标 SemanticAction、后验条件与有限输入策略／输入方式；审核编译并保存候选。
4. 点「保存可验证的技能蓝图…」，明确名称及新保存位置。点「使用此技能的观察配置 · 只读」。
5. 点「验证此技能」，核对当前窗口、实际控制绑定、输入方式、预算和后验要求；明确授权。观察正式进度；需要时点「取消本次正式运行」。
6. 只有可信验证及物理释放通过后，才点「人工审核并入库」。在既有 Gameplay 已安装技能入口刷新、选择和复用。

缺少识别器、动态目标或真实控制绑定时需要补充正式资源；本轮不会自动制造 Boss 识别器、坐标或按键事实。已编译候选不等于 VERIFIED_SKILL。一次明确试跑授权不等于 PP1 自动练习的常驻许可；后续自动练习仍走既有 PP1 / Player 权限准入。

Windows 跨盘保存的最小前置修复：现有候选以 `os.path.relpath()` 记录 Dataset 位置，在 H: Dataset / F: Blueprint 条件下会抛 `ValueError: path is on mount ...`。同盘继续保存相对位置，跨盘仅在同一字段保存明确选中的绝对位置；原 Store 仍校验 Dataset、录像及教学身份，未复制资源、改变存储协议或绕过相对模型依赖的同目录限制。

## 验证与限制

统一 focused：`tools/run_gtw4_gameplay_verified_skill_practice_focused_keep_open.bat`。
本机实际结果：35 个测试文件，946 passed in 342.06s；changed-source py_compile 8 files PASS；Architecture Guard errors=0 / warnings=0；工作树及 staged diff check PASS；统一 BAT 4/4 PASS、exit 0。新增 GTW4 测试为 42 项，两个独立来源／效果族；这些是正式产品路径加 recorded native endpoints 的 deterministic 验证，不是游戏实机验收。
新增跨链测试使用两个独立窗口／分辨率、两种语义动作及真实 RGB Observer；只记录 native 抓屏与输入端点，未注入 SceneState 或后验成功，未替换 Inbox、Runner、Verifier、Admission 或 Library。

覆盖完整运行、入库、Registry 重载及标准 Runner 复用；显式授权拒绝；目标变化；already-true / no-effect；资源／教学漂移；取消与 cleanup；重复入库；Owner 重启失去原证据；持久写入失败；自填 hash 攻击；不同观察配置拒绝；authenticated control 与原 Qt 候选界面。

Windows 实机仍需完成一次完整正例和一次拒绝／取消例，确认游戏效果、实际输入释放、审核入库及重载复用。测试端点记录不等于真实游戏试跑。未运行 Full Regression、真实游戏输入或 Astra。

既有实机证据保持原定义：VF1 已测高频帧；VF2 超过 143 秒、3823 帧、约 26.84 FPS、续期两次是取消后的显式片段恢复。VF2 正常「停止并保存」及 GTW3 用户作者化操作尚未正式验收，不在本轮改写为毕业。
