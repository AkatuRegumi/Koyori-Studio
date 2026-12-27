<div align="center">

# Koyori (コヨリ)

**An Auditable, Real-Time Windows Game & Desktop Agent Runtime**  
**可审阅、低延迟的 Windows 实时游戏与桌面智能体运行时（可替换大脑 + 确定性身体）**

[![License](https://img.shields.io/badge/Code_License-Apache_2.0-blue.svg)](LICENSE)
[![Artwork](https://img.shields.io/badge/Character_Art-All_Rights_Reserved-ff69b4.svg)](docs/assets/ART_LICENSE.md)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11-0078D6.svg)](SECURITY.md)

[中文简介](#中文简介) · [English Overview](#english-overview) · [30s Quickstart](#30-second-quickstart--30-秒跑通体验) · [3D & Game Support](#compatibility--roadmap--适配矩阵与路线图) · [MCP Guide](docs/KOYORI_EXTERNAL_AGENT_GUIDE.md)

<br/>

<table>
  <tr>
    <td align="center"><img src="docs/assets/koyori_wip_jacket.png" height="360" alt="Koyori (WIP Lineart - Jacket)"/></td>
    <td align="center"><img src="docs/assets/koyori_wip_outfit.png" height="360" alt="Koyori (WIP Lineart - Outfit)"/></td>
  </tr>
</table>

<sub>✨ <b>Koyori (コヨリ)</b> — Original character WIP lineart drawn by the author (full colored illustration coming soon!). Artwork © 2026 AkatuRegumi, <a href="docs/assets/ART_LICENSE.md">All Rights Reserved</a> (excluded from Apache-2.0).</sub>

</div>

---

## 中文简介

**Koyori（コヨリ）** 是一套面向实时游戏操作与受控桌面自动化的开源工程运行时，核心设计理念是 **「可替换大脑 + 确定性身体 + 唯一执行权 + 因果验效」**：

- **🧠 一句话编蓝图，越用越省 Token（Companion Soul Loop）**：在桌面陪伴窗里用自然语言下达需求，Koyori 先进行 **4 层本地 0-Token 能力检索**（已批准能力库 → 本地蓝图 → 待审提案 → 本地计划）；未命中时，经用户明确授权调用云端/本地大模型（DeepSeek / OpenAI / Gemini / Ollama）结合自身真实节点清单草拟标准 `Blueprint v2`，自动通过编译器 1-shot 自愈修复，**必须经人工审阅批准才落盘**，并带实时 Token 计数与熔断上限。
- **⚡ 确定性身体与低延迟响应**：批准后的技能保存为不可变 `Blueprint v2` → 编译为 `RuntimePlan` → 经**唯一 Runner**执行，不再需要大模型逐帧轮询。支持 WGC / DXGI 原生 GPU 捕获、L1/L2 多速率视觉感知、中途持键抢占（Mid-Hold Preemption）与星型多小脑仲裁（Type-C Utility Arbiter + Top-K 策略记忆）。
- **🛡️ Boss 机制躲避原语与纯像素演示场**：内置 `target.hazard_evasion_from_scene_state` 空间求解节点（单/双叠加红圈安全走位脱险、边界墙角防卡死、全屏震波优先跳跃、安全输出窗口），附带原创 **2D Boss 机制竞技场**，仅读渲染 RGB 像素即可实现零受击通关。
- **🔒 强安全与因果验效边界**：执行完成 ≠ 效果达成，严格区分 `VERIFIED` / `REJECTED` / `UNVERIFIED` / `UNKNOWN`；强制窗口身份校验、画面新鲜度门控、人工接管即时打断与终态释键确认。**绝不包含任何内核驱动、读内存或反作弊绕过。**
- **🧭 自由视角走位**。用 [3D 透视蓝图](examples/perspective_3d_combat_evasion_demo.blueprint_v2.json) 在原创演示场转动相机、跟随屏幕方位标记、判断距离、避开红圈并跳过震波。观察器只接收渲染后的 RGB 帧，所有按键和转向都在进程内模拟。
- **🔌 开放 MCP 外部大脑网关**：任何支持 MCP 的外部智能体（Claude / Codex / DeepSeek 等）都可通过 [外部 Agent 接入指南](docs/KOYORI_EXTERNAL_AGENT_GUIDE.md) 读取只读状态、提交审阅提案与观察实跑证据。

---

## English Overview

**Koyori** separates **high-level reasoning (Swappable Brain)** from **real-time physical execution (Deterministic Body)**:

```text
User Goal / Companion / External MCP Brain (Zero Execution Authority)
        │  4-tier 0-Token local lookup → optional LLM Blueprint v2 draft
        ▼
Human Review & Explicit Approval (Pending Proposal → Saved Blueprint v2)
        │
        ▼
Canonical Validator & Compiler ──▶ RuntimePlan ──▶ Unique Runner
        │                                               │
        ├─ Fresh SceneState (WGC/DXGI/OCR/YOLO/Color)   ├─ Controlled Input
        │                                               │  (Win32 SendInput +
        ├─ Star Utility Arbiter & Mid-Hold Preemption   │   Key-Up Verified)
        │                                               └─ Causal Verification
        ▼                                                  (VERIFIED/REJECTED/
Strategy Memory (Training-Only · Isolated in Live)          UNVERIFIED/UNKNOWN)
```

### Key Highlights
- **Zero-Token Skill Reuse First**: Reuses approved capabilities & local blueprints before touching any LLM API; live Token Usage Meter + configurable session budget circuit-breaker.
- **Boss Mechanic Evasion Primitive**: Built-in `target.hazard_evasion_from_scene_state` node handles single & overlapping red-circle AoE escapes, arena wall clamping, full-arena jump telegraphs, and safe attack windows purely from fresh `SceneState`.
- **100% Original Pure-Pixel Demo Arena**: Run `tools/boss_mechanic_arena_demo.py --mode demo` out of the box—Koyori observes **only rendered RGB pixels** (zero game-state oracle access) and clears red circles + shockwaves through the Unique Runner with `hits_taken = 0` and verified key release.
- **Auditable Safety Boundaries**: Standard user-mode Windows APIs only. See [SECURITY.md](SECURITY.md).

---

## 30-Second Quickstart / 30 秒跑通体验

> **Requirements**: Windows 10/11 (x64), Python 3.11.x

### 1. One-Click Environment Setup / 一键安装依赖
```powershell
.\setup_environment.bat
```
The installer creates `.venv` and installs the pinned desktop dependencies in `requirements_qt.txt`. Home, Studio and both arenas run without PyAutoGUI, pynput or Ultralytics. MCP and local OCR are optional.

### 2. Try the pixel-only arenas / 体验纯像素演示场

```powershell
# Watch the 3D demo, play it yourself, or print a reproducible scorecard
.\.venv\Scripts\python.exe -B tools\arena_3d_perspective_demo.py --mode demo --seed 7
.\.venv\Scripts\python.exe -B tools\arena_3d_perspective_demo.py --mode interactive --seed 7
.\.venv\Scripts\python.exe -B tools\arena_3d_perspective_demo.py --mode headless --seed 7

# The overhead 2D arena supports the same three modes
.\.venv\Scripts\python.exe -B tools\boss_mechanic_arena_demo.py --mode demo --duration-s 18
.\.venv\Scripts\python.exe -B tools\boss_mechanic_arena_demo.py --mode headless --duration-s 15
.\.venv\Scripts\python.exe -B tools\boss_mechanic_arena_demo.py --mode interactive
```

Move with **WASD**, jump with **Space**, fire with **J**. In 3D, move the pointer inside the window to aim. Press **Esc** to close the 3D arena.

Both demos compile a saved Blueprint v2 and use the single Runner with a simulated input backend. They never send desktop input. The [3D example](examples/perspective_3d_combat_evasion_demo.blueprint_v2.json) starts with real input disabled. `first_target_frame`, `hits_taken` and `terminal_input_release_confirmed` describe the simulated trial.

`control.camera_navigation_step` reads a fresh viewport, player position, target box or visible bearing, hazards and jump warnings. The arena observes colored markers in RGB pixels. Box area estimates distance. A new environment needs its own observations and sensitivity calibration. Without a target or bearing, the controller cannot infer the location of an invisible target.

### 3. Launch Koyori Desktop Shell & Blueprint Studio / 启动桌面主页与蓝图工作台
```powershell
.\start_koyori.bat
```
- Open **蓝图工作台 (Blueprint Studio)** → load [`examples/boss_mechanic_avoidance_demo.blueprint_v2.json`](examples/boss_mechanic_avoidance_demo.blueprint_v2.json) to inspect or edit the 18-node Boss evasion workflow visually.
- Open **陪伴与桌宠 (Companion)** → click **设置 → 对话模型** to configure DeepSeek / OpenAI / Gemini / Ollama, then use **✨ 编蓝图** to draft new blueprints with one sentence.

In **Live Trial**, check the target window and live preview, record footage or freeze a frame for calibration, then select an input method and run the preflight check. **Training & Models** guides you from dataset review and replay through snapshot creation, training, manual review and deployment to your project with a single verification run. You choose when to freeze a snapshot and when to start a trial.

**实机试跑**分三步，先核对窗口与画面，再录制素材或冻结画面标定，最后选择输入方式、预检并受控试跑。**训练与模型**依次提供数据集与回放、准备快照与训练、训练记录与人工审核、部署到项目与单次验证。冻结快照和开始试跑都需要你主动点击。

### 4. Optional Extensions / 按需安装可选扩展
| Extension | Command | Upstream License Note |
|---|---|---|
| **MCP External Brain Server** | `.\.venv\Scripts\pip.exe install -r requirements_mcp_adapter.txt` | MIT / BSD |
| **Optional local OCR** | `.\.venv\Scripts\pip.exe install rapidocr onnxruntime` | Required for OCR-based replay fixtures |
| **Optional PyAutoGUI / pynput Input** | `.\.venv\Scripts\pip.exe install -r requirements_input_optional.txt` | PyAutoGUI pulls transitive GPLv3+ (`PyMsgBox`/`MouseInfo`); `pynput` is LGPLv3 |
| **Isolated YOLO Training/Inference** | Separate `.venv-training` + `requirements_training.txt` | `ultralytics` is **AGPL-3.0** (kept strictly isolated from core `.venv`) |
| **Optional H.264 recording and replay / 连续录像与回放** | `.\.venv\Scripts\pip.exe install -r requirements_video_optional.txt` | PyAV wheels bundle FFmpeg (LGPL/GPL) |
| **Native GPU Capture Hosts (WGC/DXGI)** | `.\build_native_capture_hosts_keep_open.bat` | Pure Windows SDK C++ (Apache-2.0) |

---

## Compatibility & Roadmap / 适配矩阵与路线图

| Scenario | Status | Notes |
|---|---|---|
| **Desktop & Structured UI Workflows** | 🟢 Ready | Window binding, OCR, template matching, companion one-sentence Blueprint drafting |
| **2D / 2.5D / Fixed-Camera 3D Games** | 🟢 Ready | WGC/DXGI capture, Win32 `SendInput` scancode hold, red-circle/shockwave evasion, mid-hold preemption, multi-unit RTS tactical primitives |
| **Free-Camera 3D (TPS / FPS)** | 🟡 Synthetic arena tested | Bounded yaw/pitch, camera-relative movement, jump and evasion. Exact-window Win32 scancodes and relative mouse packets are covered by transport tests. Commercial games have not been validated. |
| **Virtual Gamepad (XInput / ViGEm)** | ⚪ Planned | Keyboard & mouse only at present |
| **Kernel Anti-Cheat Games (EAC / Vanguard / ACE / BattlEye)** | 🔴 Explicit Non-Goal | Koyori uses standard user-mode OS APIs only and will never bypass anti-cheat or scan game memory |

---

Use only in your own single-player environments or authorized LAN sessions. `bound_foreground_sendinput_scancode` activates the bound window, while `current_foreground_sendinput_scancode` requires it to be in front already. Both support keyboard input and relative mouse movement without PyAutoGUI. SendInput acts on the foreground desktop. The binding is a safety check. Absolute clicks require a separate pointer-capable backend.

仅限获准的单机或局域网场景。输入走用户态 Win32，禁止读游戏内存、绕过反作弊或用于受内核反作弊保护的环境。手柄支持仍在规划中。

## Architecture Verification / 自检与测试

```powershell
# Official Architecture Guard (must report errors=0 warnings=0)
.\.venv\Scripts\python.exe -B main.py architecture-guard --root .

# Use a fresh directory for every test run
$base = Join-Path $PWD ("runs/verify-" + [guid]::NewGuid().ToString("N"))
if (Test-Path -LiteralPath $base) { throw "Choose a new pytest directory" }
$env:QT_QPA_PLATFORM='offscreen'
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q --basetemp $base tests/test_perspective_3d_combat_evasion.py tests/test_boss_mechanic_evasion_and_arena_demo.py tests/test_companion_soul_loop_blueprint_draft_and_reuse.py tests/test_public_oss_cold_start.py
Remove-Item Env:\QT_QPA_PLATFORM
```

---

## License & Notices / 开源协议与声明

- **Source Code**: Licensed under the **Apache License, Version 2.0** — see [LICENSE](LICENSE).
- **Character Artwork & Visual Identity**: Original **Koyori (コヨリ)** character designs and lineart under `docs/assets/` are **© 2026 AkatuRegumi, All Rights Reserved** and are excluded from the Apache-2.0 license — see [docs/assets/ART_LICENSE.md](docs/assets/ART_LICENSE.md).
- **Third-Party Dependencies**: Notices & optional extension boundaries — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Safety Boundaries & Vulnerability Reporting**: See [SECURITY.md](SECURITY.md).
- **Contributing Guidelines**: See [CONTRIBUTING.md](CONTRIBUTING.md).
