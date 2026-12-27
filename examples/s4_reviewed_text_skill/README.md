# 单次删除左侧字符：正式技能审阅与 S4 联合验收

`delete_left_once.blueprint_v2.json` 是普通 Saved Blueprint v2，尚未取得 Library 批准。
复用原 WGC、RapidOCR、SceneState、SemanticAction 与唯一 Canonical Runner；一次运行最多派发一次 Backspace。
OCR 读取 `text.primary.value`，不观察光标。人工前提是 `1357|9`，目标文字为 `1359`；这些声明不是已观察事实。
1200ms TTL、因果 Before/After、WindowTarget、InputOwnership 和终态释放均保留。

## 为什么不能直接把旧 S3 Run 入库

S3 候选保留原字节及其 VERIFIED Run；其 `DRY_RUN_TEST_ONLY` 审阅不是 Library 批准，文件也未声明 Capability Export/接口。
现有 Review 必须重新核对同一 Canonical Owner 的精确终态，不能从历史 JSON 恢复执行资格。
因此这里是具有持久作者身份、正式接口与语义 Export 的独立资产，需要一次新资格运行和用户正式审阅；不篡改历史。

## 普通 Windows UI 路线

1. 正常重开 Koyori，加载新代码。用记事本打开已经准备的 `runs/s4-reviewed-text-live/koyori-s4-text.txt`；手工恢复 `13579`，把光标放在 `7` 和 `9` 之间。窗口不要最小化。
2. 在 Home → 运行环境与资源绑定，使用已经 Windows 通过的 `examples/koyori_primary_window_wgc_ocr_observation.blueprint_v2.json` 和该记事本的正式 WindowTarget。若当前 Project 尚未关联它们，在同一界面的 Project 页显式登记；不要重建资源。只读观察应显示真实 `text.primary.value=13579`。OCR 区域是原资源中的可编辑参数，不应包括文档标题或其他文字。
3. 在普通 Workbench 打开本目录的 `delete_left_once.blueprint_v2.json`。用户为这一次运行明确开启“输入实测”，保持目标前台，通过原运行热键启动一次。放开键鼠，避免触发 Player-1 接管。期望只有一次 Backspace，实际文字为 `1359`，因果效果 VERIFIED，cleanup/release 确认。若 UNKNOWN、取消或失败，保留原件，不发布、不自动重试。
4. **在同一 Workbench 会话、下一次运行或退出之前**打开 调试中心 → 运行闭环 → 技能审阅 / Library。点击“准备当前 Run 的技能入库候选”，核对原文件/SHA、Run、人工光标前提、真实效果与清理；再点击“审阅并发布至 Library…”，由用户明确确认精确候选。拒绝或证据不合格不会入库。发布不授予执行或输入权限。
5. 发布成功后，在没有活动 Run 时用 Home 原“第二玩家 · 自动准备”加载已登记的 Project 环境并建立本轮进程许可；这会正常重启 Resident，应放在新 Brain Task 之前。手工恢复 `13579` 和 `1357|9`。检查窗口绑定及真实只读 OCR。
6. Home → Resident Conversation → 高层建议 / 技能执行。选择 `provider.deepseek.api / deepseek-flash`，勾选“选择已审阅技能”。查看公开投影中的真实 OCR 历史和正式技能；不要勾选“依赖新鲜帧”，历史不得充当当前动作依据。目标可写：“请根据当前文档文字和已有能力，删除我手工摆好的光标左侧一个字符；初态13579，期望1359。不要重复执行。”不指定内部 Registry ID。用户仅为这次云发送勾选授权，点击“请求一次建议（不执行）”。
7. 核对实际 SELECT_SKILL、Registry 身份、Library 文件 SHA、动作/验证和人工前提。模型未选合法技能则保留失败，不代选。用户再独立勾选“授权本次真实输入”，点击“审阅并执行一次选定技能”并确认；原 P2S9/P2S5 会重新观察，再经 BE5/Compiler/唯一 Runner。保持目标前台且不要移动鼠标或按键。没有这次独立授权不执行。
8. 保存本次 Canonical Run、真实 Backspace 回执、Before/After、Effect Verdict、cleanup/release。若为 VERIFIED，应为 `13579→1359`；其他状态如实记录。最后单独重新勾选一次云发送授权，点击“同任务下一次建议”，核对同 Session 的新 Turn 消费真实 Recent Action Result；不自动再运行技能。

## 核账字段与资格

保留资格运行与 S4 运行的 Run ID、源/Library SHA、Review candidate/hash/reference、Registry revision、Session/Turn/Request、Provider/model、逐次 cloud/execution/live consent、Dispatch/InputReceipt、Frame source/generation/原时间/TTL、Effect、Terminal Cleanup/Input Release、Recent Action Result。
S4 执行的 Strategy Commit 权限为 false；Library 发布只有第4步的人审操作。两者不互相继承。

源码与隔离 I/O focused 通过不等于 Windows/DeepSeek 联合 PASS。本轮没有新云调用、真实输入或实际用户 Library 批准，S4 整章保持 NOT SEALED。
