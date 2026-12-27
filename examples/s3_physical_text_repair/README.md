# S3：一次文本动作的真实效果修订

原错误蓝图：
`<path-to-koyori>\examples\s3_physical_text_repair\delete_left.blueprint_v2.json`

独立临时文件已准备好（不是 S2 文件）：
`<path-to-koyori>\runs\s3-physical-text-live\koyori-s3-text.txt`

初始文件内容为 `13579`。目标是删除光标左侧的 `7`，得到 `1359`。
原版本错误选择已有的向前删除动作。蓝图每个 Run 最多派发一次动作，
验证轮询只获取观察，不重复按键。没有策略记忆节点、自动续跑或技能发布。

## Live A：原版本，一次明确授权

1. 用记事本打开上面的 **S3** 临时文件，保持该标签页活动、窗口未最小化。
   复用 S2 已校准的记事本布局/缩放：1101×666 客户区、100% 缩放，
   首行位于既有 OCR 区域。无需创建 Observer、填写资源 ID 或修改 JSON。
2. 普通 Workbench 打开 `delete_left.blueprint_v2.json`。从“运行 → 绑定窗口”
   选择标题包含 `koyori-s3-text.txt` 的准确记事本窗口，设为 primary 产品目标。
   Resident 应在普通 Home 显示正常运行；不要恢复旧输入授权。
3. 确认文本为 `13579`，点击编辑区，手工按 **End、Left**，留在 `1357|9`，
   无选择区域。观察会核对文本，不识别光标位置。
4. 在 Koyori 显式开启本次“输入实测”，回到记事本确认光标。
   按一次已注册的“运行当前蓝图”全局热键（默认 Ctrl+Alt+F9，以 UI 为准），
   松开组合键，等待终态；期间不操作键鼠。不要连续按运行。
5. 原版本预期只发一次 Delete，文本成为 `1357`。在“调试中心 → 运行闭环”
   核对本次新 Run：执行输入已接受，Before=`13579`、After=`1357`、
   因果 Effect=`REJECTED`、Goal FAILED、终态释放确认。
   顶层应 FAILED，错误 `TEXT_EDIT_GOAL_NOT_VERIFIED`。
   若为 UNKNOWN、取消、无候选或没有输入，保留原回执并停止，不将它改记为 REJECTED。

运行结束后关闭“输入实测”。不要重复运行原错误版本。

## 同会话请求实际 Brain 提案与审阅

1. 保持同一 Workbench 会话，进入“调试中心 → 错误 → 失败修订”。
   应显示上述真实 Run/REJECTED，允许请求提案；跨进程 Journal 不恢复修订 Outcome。
2. 确认 Provider 为 `provider.deepseek.api / deepseek-flash`。
   可从“Brain Provider 配置…”显式更换模型；使用已保存的凭据，不需再次粘贴 Key。
   本样例不会自动改动用户保存的 Provider 选择。
3. 目标可填写：

   > 在用户已准备的临时文本13579、光标位于最后一个字符之前的条件下，删除光标左侧字符，最终文本必须是1359。根据刚完成的真实失败提出最小动作选择修订；保持初始条件、目标、验证契约、资源、权限和执行连接不变。未知效果不能作为失败事实，实际改善只能由新Run验证。

   确认允许公开该投影后，勾选本次云发送授权，点“请求 Brain 修订”。
   不预填正确 patch，不自动换模型或用测试答案代替响应。
4. 查看实际 Typed Edit、原/候选 SHA 和标准编译结果。唯一可接受的业务变化是
   `dispatch_a` 的 `executor_bindings` 中动作选择；Verifier 仍必须是
   `text.display.value / eq / 1359 / required_fresh=true`，初态仍为 `13579`。
   当前语义动作在正式 GameControlProfile 中已有映射，模型无需改资源。
   放宽目标/Verifier、改输入原文、加动作、改连接或绕过检查的提案应点“拒绝候选”。
   现有通用 Typed Edit ABI 会展示这些可编辑参数，**不自动判断业务目标是否被偷换**；
   精确候选必须由用户审阅。编译通过本身不代表方案合理。
5. 合理候选可点“接受当前候选用于干运行”，保存正式 APPROVED 审阅。
   这仅批准精确候选的干运行，不授权真实输入或 Library 发布。
   **本次无需点击“重新验证（无物理输入）”来取得外部效果**；普通干运行不会编辑记事本。
   记录面板显示的独立候选完整路径 `repair-<实际ID>.blueprint_v2.json` 及 SHA。
   原蓝图不会覆盖。无进展/错误/超时提案如实保留，不自动继续执行。

## Live B：独立候选，另一次明确授权

1. 在普通“文件 → 打开蓝图”打开面板给出的精确候选文件。
   不手改 JSON、不覆盖原文件；文件或候选身份变化时停止，不能借旧审阅继续。
2. 用户手工把 **S3** 临时文本恢复为 `13579`，按 End、Left，留在 `1357|9`。
   再次确认同一目标窗口/活动标签页，必要时从正常绑定窗口入口重新选择。
   目标绑定由现有产品 Window Target Owner 管理，不修改候选内容。
3. 在普通 Workbench 为这次新 Run 显式开启“输入实测”，回到记事本，
   使用一次正常运行热键。干运行审阅不传递物理权限；本次重新经过
   WindowTarget、freshness、InputOwnership 和 Final Admission。
4. 只有真实动作及其新鲜因果 After 证明 `13579 → 1359`，独立 Run 的
   Effect=`VERIFIED`、cleanup/release 确认，才算本次改善通过。
   UNKNOWN、输入未发出、来源/generation 变化或取消均不能当成成功；不自动重试。
   完成后关闭“输入实测”，保留文件与两次 Run。

## 看哪些原始证据

在“运行闭环 → 任务历史”按原始 Run ID 查看终态/Receipt，在节点输出中查看
`dispatch_a` 的 DispatchReceipt、SemanticActionResult（Before/After Scene、
窗口/source/generation、输入回执、causal_verification）及 `goal_close_a` 的 Goal。
原生采集 Frame ID/时间戳和 issue anchor 必须对应本次 Run，不能拿旧截图代替 After。
默认磁盘原件为 `runs/latest/canonical_runs/<实际RunID>/canonical_run_evidence.json`，
模型提案在 `runs/latest/repair_proposals/`，审阅在现有 Library 的 pending_reviews。
如 Workbench 设置了其他运行输出目录，以实际路径为准。不要清理这些原件。

## 准备验证的边界

Saved v2 有持久 project_uid；9 个可编辑节点、31 条连接、9 个资源绑定，
符合原 EBA2/EBA3 预算。采集与输入复用 S2 的正式资源；TTL 仍为1200ms，
输入策略 max_dispatches=1，未添加专用 Runtime/Runner/Observer。

`tests/test_s3_physical_text_blueprint.py` 只隔离文本传感与输入端口，仍由正式
Canonical/唯一 Runner/通用 SemanticAction/因果 Verifier 产生回执。
确定性 Recording Provider 只用于回归，未接入样例产品配置。
原错误动作 REJECTED、UNKNOWN、初态不符零派发、审阅及独立候选 VERIFIED
均属 Recording-only；普通 Qt 打开/修订/候选再打开属无物理输入自动化。

Windows 新窗口的真实绑定/OCR、实际 DeepSeek 新提案质量与两次物理效果仍待用户操作。
准备通过不等于 Physical Live PASS，S3 整体仍 NOT SEALED，S4 未启动。
