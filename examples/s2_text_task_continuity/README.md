# S2 临时文本两步实测

普通 Qt Workbench 直接打开 `text_two_step.blueprint_v2.json`。复用已有
`runs/s2-text-live-20261107/koyori-s2-text.txt`，不重新创建文件，不运行 S1 蓝图。

## 一次授权运行

1. 从原有 Koyori 启动入口进入 Workbench，打开上述 Saved Blueprint。
2. 在 **运行 → 绑定窗口** 选择 `koyori-s2-text.txt - Notepad`，设为正式
   primary 产品目标。保持该文件为活动标签页、窗口未最小化；当前配置已用
   1101×666 客户区、100% 缩放只读校准，不改变记事本工具栏/缩放布局。
3. 文件应仍为 `13579`。点击编辑区，手工按 End、Left，将光标留在
   `1357|9`，不要选中文字。OCR 验证文本，不证明光标位置。
4. 在 Koyori 明确开启本次 **输入实测**；回到记事本，确认光标仍在上述位置。
   使用已注册的“运行当前蓝图”全局热键一次（默认 Ctrl+Alt+F9，以 UI
   实际注册结果为准），松开组合键，此后不操作鼠标或键盘。
5. 正常路径先等待 8 秒，发一次 Backspace：`13579 → 1359`；取得真实因果
   VERIFIED 后再等待 8 秒，发一次 Delete：`1359 → 135`。等待便于人工
   中止，不增加 SceneState TTL。每次派发前重新观察；动作最多两次，
   UNKNOWN/REJECTED/不匹配均停止，不自动重发动作。

完成后关闭“输入实测”。在 **调试中心 → 运行闭环 → 任务历史 →
刷新任务历史（只读）** 查看原始 Run、两条 VERIFIED 派发步骤、终态输入释放。
不能仅凭“运行 completed”签收效果。

若要验证步骤间取消，可在第一次已验证的编辑后、第二个等待期间显式取消；
不要另行重新运行完整两步蓝图。当前文本及历史须保留，先读回实际回执。

## 重启后的只读连续性及剩余步骤

关闭完整 Qt 进程，再经同一入口打开同一个 Saved 文件，刷新任务历史。
历史应保留原 Run/Receipt，当前 host epoch 更新；重启不自动执行，授权不恢复。
若验收要求同时重启 Resident，从普通 Home 正常 Stop，确认进程退出，再 Start；
不要使用强杀或重建数据目录。

仅当历史证明第一步 VERIFIED、第二步未执行，而且当前真实文本为 `1359`，
才人工审阅并打开 `text_remaining_step.blueprint_v2.json`，手工将光标放在
`135|9`（End、Left），另行授权一次新 Run。它只执行一次 Delete 并验证 `135`，
具有独立 Saved 身份和 goal revision 2；这是新的请求，不恢复旧 Runner。
已经完成两步时无需运行此文件，不覆盖或清空当前文本。

## 已完成验证的边界

- 两份 Saved 配置经标准 Compiler、Blueprint Guard。
- Recording-only：Canonical/Resident → 唯一 Runner → 资源生成的通用
  SemanticAction/InputService → 因果 Verifier → Terminal Cleanup → Durable Journal。
  两步 VERIFIED、UNKNOWN 停止、初始值不匹配零派发、仅执行剩余步骤共 6 项通过。
  隔离 I/O 只提供文本样本和编辑行为，不提供效果 verdict 或终态回执。
- Windows 只读：当前目标 WGC/OCR 连续帧 1/2/3 识别 `13579`；决策时年龄
  656/516/641ms，TTL 原样 1200ms。记录在原 Session 的 `evidence/readonly-steady-*.json`。
- 没有发送真实键鼠；Live 与 S2 SEALED 尚未签收。本配置不包含策略记忆选择或提交，
  不修改已有 S1 Memory。观察链、输入授权及最终准入仍由正式产品 Owner 负责。

配置仅使用现有 WindowBinding、WGC、RapidOCR、SceneState、Candidate/Goal、
SemanticAction 和 Verifier；没有启动 BAT、专用 Runner 或新产品逻辑。
