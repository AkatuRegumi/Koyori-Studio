[English](README.md) | [简体中文](README_zh.md)

# Koyori

用画面识别和可审阅的蓝图控制 Windows 桌面与游戏，让每次操作的实际效果都有据可查。

[![Windows 自动测试](https://github.com/AkatuRegumi/Koyori-Studio/actions/workflows/ci-windows.yml/badge.svg)](https://github.com/AkatuRegumi/Koyori-Studio/actions/workflows/ci-windows.yml)
[![代码许可](https://img.shields.io/badge/Code_License-Apache_2.0-blue.svg)](LICENSE)
[![美术版权](https://img.shields.io/badge/Character_Art-All_Rights_Reserved-ff69b4.svg)](docs/assets/ART_LICENSE.md)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB.svg)](https://www.python.org/)
[![平台](https://img.shields.io/badge/Platform-Windows_10%2F11-0078D6.svg)](SECURITY.md)

<table>
  <tr>
    <td width="50%"><img src="docs/assets/demo_3d_parallax_outpost.gif" alt="3D 视差前哨 · 转向、闪避与跳跃" width="100%"></td>
    <td width="50%"><img src="docs/assets/demo_2d_boss_arena.gif" alt="2D 首领竞技场 · 躲避与反击" width="100%"></td>
  </tr>
  <tr>
    <td align="center">3D 视差前哨 · 转向、闪避与跳跃</td>
    <td align="center">2D 首领竞技场 · 躲避与反击</td>
  </tr>
</table>

两段录像分别来自 [3D 蓝图](examples/perspective_3d_combat_evasion_demo.blueprint_v2.json) 和 [2D 蓝图](examples/boss_mechanic_avoidance_demo.blueprint_v2.json) 的实际运行。Koyori 只看渲染后的 RGB 像素，竞技场在进程内模拟键鼠输入。

[像素发现测试](tests/test_y_series_discovery_and_transfer.py)在合成场景中通过背景纹理测量镜头响应，并在两台装置上复验可逆交互后提交待审蓝图。[干扰与探索测试](tests/test_z_series_causal_discovery_graduation.py)还检查无关通知误判，以及在单次授权下试探可逆按键组合并提交待审提案。

## 工作原理

```text
人工审阅的蓝图 v2 → 校验与编译 → 运行计划
                                   ↓
窗口画面 → 场景状态 ───────────→ 唯一执行器
                                ↓       ↑
                             输入准入   │
                                ↓       │
                             执行动作 → 新画面
                                         ↓
                                     效果结论
```

复用已批准的本地能力时，可以完全不调用模型。陪伴助手或[外部智能体](docs/KOYORI_EXTERNAL_AGENT_GUIDE.md)可起草蓝图，交给你审阅。保存草稿和允许真实键鼠操作需要分别确认。

用一句话起草多阶段任务时，陪伴助手会先查找项目中已保存的计划。中断后，议程会显示哪些成果仍有效、哪些步骤需要重做或由你确认。
在 Home 审阅计划并授权后，常驻端可逐步推进。动作是否生效还不明确时，重启后仍会暂停该步骤，直到新画面能证明结果或你亲自确认。

[执行器](docs/ARCHITECTURE.md)会分别记录流程有没有跑完、目标有没有达成。没执行到效果检查时记为 `UNVERIFIED`。经过检查后，效果得到证实记为 `VERIFIED`，明确未达成记为 `REJECTED`，证据不足记为 `UNKNOWN`。

## 30 秒上手

准备好 64 位 Windows 10 或 11 和 Python 3.11，在仓库根目录打开 PowerShell。首次运行第一条命令会创建 `.venv` 并安装[桌面依赖](requirements_qt.txt)，下载时间另计。装好后任选下面一条演示命令即可。

```powershell
.\setup_environment.bat
.\.venv\Scripts\python.exe -B tools\arena_3d_perspective_demo.py --mode demo --seed 7
.\.venv\Scripts\python.exe -B tools\boss_mechanic_arena_demo.py --mode demo --duration-s 18
```

将运行模式换成 `--mode headless` 可直接查看成绩，换成 `--mode interactive` 可以自己玩。两座演示场都无需模型权重、接口密钥或桌面控制授权。

运行 `.\.venv\Scripts\python.exe -B tools\dynamic_unfamiliar_arena_exam.py`，可用合成 RGB 画面、回放时钟和模拟输入，测试按钮重排后的定位与移动目标遮挡后的重寻。

- 双击 [`start_koyori.bat`](start_koyori.bat) 启动 Koyori，从主页打开蓝图工作台，查看示例的节点与连线。
- 使用结束后，双击 [`stop_koyori_resident.bat`](stop_koyori_resident.bat) 停止常驻进程。

## 本地识别与原生键鼠

**本地 ONNX 检测**。桌面环境自带 ONNX Runtime，支持固定 RGB 输入尺寸 `[1, 3, H, W]` 的本地 `.onnx` 检测模型。模型应输出原始 YOLO 框和类别分数，可带目标置信度。通过 `names`、`class_names` 或 `labels` 按编号提供类别名。模型经审核、绑定观察器并获准使用后才能参与观察。默认使用 CPU，CUDA 与 DirectML 需有对应的执行提供程序。程序不附带或自动下载权重。

**原生 Win32 键鼠**。绑定窗口后，可选择激活目标或要求它已在前台。原生后端通过 `SendInput` 发送键盘扫描码、鼠标绝对或相对位移、按键、拖拽和滚轮操作。实跑前核对窗口身份、画面时效和授权。人工接管会中止执行，无法确认释键时阻止后续输入，等待本机用户核验。

核心环境不需要 PyAutoGUI、pynput、PyTorch 或 Ultralytics。文字识别、录像、训练与其他输入方式的可选依赖见[第三方声明](THIRD_PARTY_NOTICES.md)。

## 桌面工作台

**蓝图工作台**展示 2D 竞技场如何从画面中识别危险、选择躲避方向并执行动作。

![蓝图工作台中的 2D 示例](docs/assets/ui_blueprint_studio.png)

**实机试跑**分三步。先核对窗口与画面，再录制素材或冻结画面标定，最后选择输入方式并预检试跑。图中冻结的是 3D 演示场的一帧画面。

![实机试跑工作台中的演示场画面](docs/assets/ui_live_trial_workbench.png)

## 隔离考场验证了什么

- **Z · 因果探索。** 对比静止观察与实际操作，提出不同假设并重复试探，区分动作效果和无关动画。
- **AA · 第二天上班。** 探索方案经审阅保存、实跑模式验效和明确批准后才能入库。新进程按精确版本复用。效果被否定时，可重新探索、审阅并验证新版，保留旧版记录。
- **AB · 陌生仓库。** 从移动视口的 RGB 画面发现未知物体，利用背景位移记住走过的区域，用可逆按键复核局部线索。无法确认目标时停止求助。运行 `python -m pytest -q -s tests/test_ab_unfamiliar_warehouse_graduation.py` 查看逐组成绩。

这些测试使用隔离的显示与输入端口，由测试脚本模拟人工审阅决定。AB 需要有纹理的画面、固定步长的四向移动、已批准的按键和可见的完成标准。地图仅在本次会话有效，未覆盖任意操作方式，也不会自行发布新技能。

在 `rgb_discovery` 观察器中选择 `presence_flag` 输出，设置 `survey: true`，用 `survey_controls` 将 `left/right/up/down` 映射到已批准的移动键。另需一至两个经审阅的可逆交互键。

## 适用范围

| 场景 | 当前边界 |
| --- | --- |
| Windows 桌面 | 可绑定窗口、匹配模板和运行本地检测，文字识别按需安装。 |
| 2D 与固定视角 | 已在示例竞技场用模拟输入验证躲避。换用其他界面需要重新配置观察和验效。 |
| 自由视角 3D | 合成场景覆盖水平转向、俯仰和走位。真实镜头灵敏度、采集延迟与具体游戏兼容性仍需实测。 |
| 手柄 | 虚拟手柄支持仍在规划中。 |
| 受保护的软件 | 仅使用用户态系统接口。无内核驱动，不读取进程内存，不绕过反作弊。 |

请仅在允许自动化的场景使用，例如自己的单机或局域网测试环境。详见[安全说明与问题报告](SECURITY.md)。

## 认识 Koyori（原创角色立绘）

<p align="center">
  <img src="docs/assets/koyori_wip_jacket.png" alt="Koyori 外套线稿" width="38%">
  <img src="docs/assets/koyori_wip_outfit.png" alt="Koyori 服装线稿" width="38%">
</p>

两张线稿均由作者手绘，尚在创作中。**© 2026 AkatuRegumi, All Rights Reserved**。角色设计、线稿和视觉标识不在 [Apache-2.0 代码许可](LICENSE)的授权范围内，详见[美术版权声明](docs/assets/ART_LICENSE.md)。

[参与贡献](CONTRIBUTING.md) · [Windows 自动测试](.github/workflows/ci-windows.yml)
