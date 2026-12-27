# Koyori 外部 Agent 快速上手说明书

本指南面向通过 MCP 接入 Koyori 的外部 Agent（如 DeepSeek DSH、Claude、Codex 或自定义客户端），帮助你快速理解 Koyori 的能力分层、标准工作流、28 个 MCP 工具与常见避坑点。

> **核心定位**：Koyori 不是裸键鼠脚本，而是完整的 **Saved Blueprint v2 → Canonical Validator/Compiler → RuntimePlan → 唯一 Runner → 通用 Services/Executor/Controller → Result/Receipt/Evidence** 运行时。  
> 外部 Agent 负责**理解规则、规划、探索、起草蓝图/补丁与诊断失败**；**落盘保存、真实输入授权、安全隔离恢复与正式能力入库均由本地用户确认**。

---

## 1. 接入方式与前提

- **MCP 服务端入口**：`integration_workers/koyori_mcp_server.py`（本地 stdio，依赖 `mcp==2.0.0`）
  ```powershell
  .\.venv\Scripts\python.exe -B integration_workers\koyori_mcp_server.py --project-root <path-to-koyori>
  ```
  如需额外开放蓝图读写目录，可追加 `--allow-root <dir>`。
- **使用前本地准备**：
  1. 用户已启动 Koyori Home / Resident（`start_koyori.bat` 或 `start_koyori_as_admin.bat`；若目标窗口为管理员权限，MCP 客户端进程权限需匹配，可用 `koyori_status` 检查 `process_elevated`）。
  2. 实时观察与真实键鼠操作前，用户需在 **Koyori Home → 系统与维护 → 外部接管授权** 签发有效授权票（指定目标窗口或显示器、是否允许真实输入、有效期与步数上限）。
  3. 当 Koyori 侧更新 `koyori_mcp_server.py` 后，外部客户端需重启该 MCP 服务进程以加载最新参数签名。

---

## 2. 上岗前必调的 3 个只读工具（不要凭猜测推断能力边界）

1. **`koyori_status()`**  
   检查 Resident 状态、进程提权状态（`process_elevated`）及安全隔离状态。若处于隔离状态，直接回报用户恢复，不要继续盲试。
2. **`koyori_authoring_guide(topic="all")`**  
   获取 Koyori 官方 L1/L2/L3 分层说明、最小可编译蓝图骨架及常用模式（例如 `topic="visual_aim"` 可查看 3D/通用视觉对准闭环骨架）。
3. **`koyori_query_learned_capabilities()`** 与 **`koyori_query_authoring_catalog(...)`**  
   **优先复用已有已批准能力，再考虑组合，最后才从零探索。** 目录查询不仅能查 NodeSpec 与后端，指定白名单内蓝图后还可查已有区域（region）、模板引用与视觉锚点。

---

## 3. 标准 7 步协作闭环（从探索到零 Token 复用）

```text
① 查已有能力 → ② 组合或实时探索 → ③ 导出识别驱动蓝图 → ④ 用户在 Home 审阅保存
      ↓                                                              ↓
⑦ 批准入库零 Token 复用 ← ⑥ 证据诊断与最小补丁修订 ← ⑤ 受控干跑/实跑并核验 VERIFIED
```

1. **优先规划复用与组合**  
   - 用 `koyori_draft_capability_plan` 基于现有已批准能力生成只读任务计划草稿（清晰标出已具备能力、待填参数与未学会缺口）。
   - 能力齐全时，用 `koyori_propose_composed_blueprint` 生成组合蓝图提案（支持 `repeat_count`、`round_wait_ms`、步骤标量参数绑定及有界恢复 `max_recovery_attempts`）。
2. **需要新任务探索时走 Computer Use**  
   - `koyori_computer_use_start` → `koyori_computer_use_observe`（推荐传 `crop_window_ref` 裁剪目标窗口，带 0.1~0.9 坐标网格）→ `koyori_computer_use_act`（推荐传 `observe_after_ms=300..1500` 一步带回后验画面与新 `frame_id`，省一半往返）→ `koyori_computer_use_stop`。
3. **导出识别驱动蓝图（默认且强烈推荐）**  
   - `koyori_export_computer_use_blueprint(targeting_mode="recognition", ...)`：从原始高清证据帧自动裁片并附加等待/效果断言，避免窗口位移或分辨率变化导致坐标失效；如需补裁新模板可用 `koyori_crop_observation_template`。
4. **提示用户在 Home 审阅保存**  
   - 新蓝图、组合蓝图与补丁均进入统一待审队列，不会直接改盘。提示用户在 **Koyori Home → 系统与维护 → 待审蓝图与补丁** 审阅并保存（可用 `koyori_get_patch_status` 查询审阅状态）。
5. **受控试跑与结果核验**  
   - 先 `koyori_run_saved_blueprint(dry_run=True)` 干跑校验，再在授权下实跑；用 `koyori_get_run_status` 查看 `execution_completed`、`effect_verdict`、`task_progress` 与 `failure_provenance`。
6. **失败自检与证据驱动修订**  
   - 失败或出现识别近失/歧义时，调用 `koyori_diagnose_run_repair` 和 `koyori_query_evidence_summary` 获取脱敏诊断与建议（有独立录像时可用 `koyori_run_l2_replay` 离线复核），再调用 `koyori_propose_blueprint_patch` 提交最小修订补丁。
7. **正式能力入库**  
   - 实跑拿到 `VERIFIED` 因果回执后，由用户在 **Home → 能力库管理 → 审阅已验证 Run** 批准发布；后续执行直接走零 Token 复用。

---

## 4. MCP 工具速查表（28 个）

| 分组 | 工具名 | 用途 |
|---|---|---|
| **状态与导航** | `koyori_status` | Resident 健康、权限与隔离状态 |
| | `koyori_authoring_guide` | 官方分层指南、最小可编译骨架、`visual_aim` 等专题 |
| | `koyori_query_authoring_catalog` | 查询节点、端口、后端及指定蓝图的区域/模板/锚点 |
| | `koyori_query_learned_capabilities` | 查询已批准能力库（接口、适用条件、副作用策略） |
| **实时探索** | `koyori_computer_use_status` | 查看当前授权票与会话状态 |
| | `koyori_computer_use_start` | 开启受控 Computer Use 会话 |
| | `koyori_computer_use_observe` | 实时截屏（原生 `ImageContent` 返回，支持窗口裁剪） |
| | `koyori_computer_use_act` | 执行受控键鼠动作（支持 `observe_after_ms` 后验观测） |
| | `koyori_computer_use_stop` | 结束会话并确认释键 |
| | `koyori_crop_observation_template` | 从当前授权帧裁剪新模板 PNG |
| | `koyori_export_computer_use_blueprint` | 将实操轨迹导出为待审蓝图（默认 `recognition` 模式） |
| **规划与组合** | `koyori_draft_capability_plan` | 基于已批准能力生成只读任务计划草稿 |
| | `koyori_propose_composed_blueprint` | 提交多步组合蓝图提案（含循环、参数与有界恢复） |
| **蓝图与补丁** | `koyori_list_blueprints` | 列出白名单根目录下的蓝图 |
| | `koyori_read_blueprint` | 读取蓝图结构与 `candidate_sha256` |
| | `koyori_validate_blueprint` | 正式校验与编译检查（返回完整诊断） |
| | `koyori_propose_new_blueprint` | 提交全新蓝图提案（失败时返回脱敏编译诊断） |
| | `koyori_propose_blueprint_patch` | 提交 Typed Patch 修订提案 |
| | `koyori_get_patch_status` | 查询待审提案状态 |
| | `koyori_read_stage_context` | 读取 Task Space 阶段上下文 |
| | `koyori_propose_outline_stage_fill` | 提交阶段级填充提案 |
| **受控试跑** | `koyori_run_saved_blueprint` | 经 Resident 试跑已保存蓝图（默认 `dry_run=True`） |
| | `koyori_get_run_status` | 查询运行进度、效果判定、失败节点与释键回执 |
| | `koyori_stop_run` | 停止指定试跑 |
| **证据与修复** | `koyori_inspect_recent_runs` | 查看近期运行摘要与识别健康 |
| | `koyori_query_evidence_summary` | 查看因果证据摘要、StrategyMemory 与隔离原因 |
| | `koyori_diagnose_run_repair` | 基于识别黑匣子/近失/歧义/OCR 差异生成只读修订建议 |
| | `koyori_run_l2_replay` | 离线 L2 回放验证 |

---

## 5. 高频避坑与红线清单

- **`base_sha256` 必须填 `candidate_sha256`**：提交 `koyori_propose_blueprint_patch` 时，传 `koyori_read_blueprint` 返回的 `candidate_sha256`，不要传磁盘原始文件哈希。
- **区分「跑完了」和「做成了」**：`receipt.ok == True` / `execution_completed == True` 只代表没抛异常；必须核对 `effect_verdict`（`VERIFIED` 才表示因果证实，`UNVERIFIED`/`UNKNOWN` 不代表目标达成）。单次 `act` 返回 `effect_verified: false`，需结合后验观测判断。
- **蓝图路径白名单**：默认仅允许操作 `examples/` 与 `runs/`（或启动时通过 `--allow-root` 显式授权的目录），越界路径会被拒绝。
- **3D 视角与组合长按**：锁定视角转动使用 `mouse_move_relative(dx, dy, steps)` 与 `visual_aim` 闭环骨架；需要同时按住多键（如冲刺）使用带 `hold_ms` 的 `hotkey`，不要用 `key_sequence` 模拟组合按住。
- **硬安全边界不可绕过**：
  - 严禁绕过 Koyori MCP 直接用 PyAutoGUI / Win32 API 向目标窗口发输入；
  - 遇到 `human_takeover`、授权过期、窗口身份漂移或安全隔离（`QUARANTINED`）时，必须立即停止并告知本地用户处理；
  - 外部 Agent 永远不直接修改用户本地 `resident_state/`、StrategyMemory、能力库注册表或未审阅蓝图文件。
