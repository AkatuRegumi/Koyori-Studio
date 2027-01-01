[English](README.md) | [简体中文](README_zh.md)

# Koyori

Build Windows desktop and game agents that read pixels, run reviewed blueprints and verify outcomes.

[![Windows CI](https://github.com/AkatuRegumi/Koyori-Studio/actions/workflows/ci-windows.yml/badge.svg)](https://github.com/AkatuRegumi/Koyori-Studio/actions/workflows/ci-windows.yml)
[![License](https://img.shields.io/badge/Code_License-Apache_2.0-blue.svg)](LICENSE)
[![Artwork](https://img.shields.io/badge/Character_Art-All_Rights_Reserved-ff69b4.svg)](docs/assets/ART_LICENSE.md)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11-0078D6.svg)](SECURITY.md)

<table>
  <tr>
    <td width="50%"><img src="docs/assets/demo_3d_parallax_outpost.gif" alt="3D · Parallax Outpost — turn, dodge and jump" width="100%"></td>
    <td width="50%"><img src="docs/assets/demo_2d_boss_arena.gif" alt="2D · Boss Arena — evade and counter" width="100%"></td>
  </tr>
  <tr>
    <td align="center">3D · Parallax Outpost — turn, dodge and jump</td>
    <td align="center">2D · Boss Arena — evade and counter</td>
  </tr>
</table>

Both recordings come from actual runs of the [3D](examples/perspective_3d_combat_evasion_demo.blueprint_v2.json) and [2D](examples/boss_mechanic_avoidance_demo.blueprint_v2.json) examples. The agent sees only rendered RGB frames. The arenas simulate keyboard and mouse input inside the process.

The [RGB discovery tests](tests/test_y_series_discovery_and_transfer.py) use synthetic scenes to measure camera response from background texture and test reversible interactions on two devices before proposing a blueprint for review. [Interference and exploration tests](tests/test_z_series_causal_discovery_graduation.py) check unrelated notifications and explicitly authorized reversible key trials that produce reviewable drafts.

## How it works

```text
Reviewed Blueprint v2 → Validator & compiler → RuntimePlan
                                                   ↓
Window pixels → SceneState ────────────────→ Single Runner
                                              ↓        ↑
                                       Input checks    │
                                              ↓        │
                                       Action → New frame
                                                   ↓
                                          Effect verdict
```

The desktop app can reuse an approved skill locally without a model call. A companion or [external agent](docs/KOYORI_EXTERNAL_AGENT_GUIDE.md) can draft a blueprint for review. Saving a draft and authorizing real input are separate decisions.

Ask the companion for a multi-stage plan. It checks saved project plans first and shows which steps still hold, need rework or require manual confirmation after an interruption.
After you review the plan and grant permission in Home, Resident can work through the steps. If an action’s outcome is unclear, restarting keeps that step on hold until a fresh observation or your explicit decision resolves it.

The [runtime](docs/ARCHITECTURE.md) records execution and effects separately. A completed run can still be `UNVERIFIED` if no effect check ran. A check can confirm the effect (`VERIFIED`), disprove it (`REJECTED`) or lack usable evidence (`UNKNOWN`).

## 30-Second Quickstart

Use Windows 10 or 11 x64 and Python 3.11. Open PowerShell in the repository root. The first command creates `.venv` and installs [desktop dependencies](requirements_qt.txt). Allow extra time for that download. Then pick either demo.

```powershell
.\setup_environment.bat
.\.venv\Scripts\python.exe -B tools\arena_3d_perspective_demo.py --mode demo --seed 7
.\.venv\Scripts\python.exe -B tools\boss_mechanic_arena_demo.py --mode demo --duration-s 18
```

Use `--mode headless` for a scorecard or `--mode interactive` to play. No model weights, API key or desktop control permission is needed for the demos.

Run `.\.venv\Scripts\python.exe -B tools\dynamic_unfamiliar_arena_exam.py` to test reordering buttons and moving targets behind cover using synthetic RGB frames, a replay clock and simulated input.

- Run [`start_koyori.bat`](start_koyori.bat) to open Home, then launch Blueprint Studio to inspect the examples.
- Run [`stop_koyori_resident.bat`](stop_koyori_resident.bat) to stop the resident process when you finish.

## Local vision and input

**ONNX detection.** The desktop core includes ONNX Runtime. Select a local `.onnx` detector with fixed RGB input `[1, 3, H, W]` and raw YOLO boxes and class scores, with or without objectness. Supply names in class ID order via `names`, `class_names` or `labels`. Approve and bind the model to an observer before use. CPU is the default. CUDA and DirectML require an available provider. No weights are bundled or downloaded.

**Native Win32.** Bind a window and choose whether to activate it or require it to be in the foreground already. The native backend uses `SendInput` for scan codes, absolute and relative mouse motion, buttons, drags and scrolling. Real runs check window identity, fresh observations and permission before dispatch. Manual takeover stops execution. Unconfirmed releases block further input pending local review.

The core runs without PyAutoGUI, pynput, PyTorch or Ultralytics. See [third-party notices](THIRD_PARTY_NOTICES.md) for optional OCR, recording, training and input packages.

## Desktop tour

**Blueprint Studio** shows the 2D arena's observation, evasion and action nodes.

![Blueprint Studio with the 2D example](docs/assets/ui_blueprint_studio.png)

**Live trial** takes three steps. Check the window and picture, record or freeze a frame, then select an input method and run the preflight check. This preview uses a frozen frame from the 3D demo.

![Live trial with a synthetic arena frame](docs/assets/ui_live_trial_workbench.png)

## What the isolated trials demonstrate

- **Z · Causal discovery.** Quiet controls, competing explanations and repeated probes help separate an action's effect from unrelated animation.
- **AA · Second workday.** A reviewed blueprint must pass a live-mode trial with verified effects before explicit publication. A fresh process reuses the pinned version. When the effect is rejected, another reviewed trial can produce a new revision without rewriting the old one.
- **AB · Unfamiliar warehouse.** A moving RGB viewport supplies unknown objects and background motion. The agent maps reachable views, checks local cues with reversible keys and asks for help when it cannot establish the goal. Run `python -m pytest -q -s tests/test_ab_unfamiliar_warehouse_graduation.py` to see the scorecards.

These tests use isolated input and display ports and scripted review decisions. AB assumes textured scenes, fixed cardinal steps, an approved control set and a visible completion criterion. Its map lasts one session. It does not learn arbitrary controls or publish new skills automatically.

Use `rgb_discovery` with `presence_flag`, `survey: true` and a `survey_controls` mapping from `left/right/up/down` to approved movement keys. The session also needs one or two reviewed reversible interaction keys.

## Compatibility

| Use case | Scope |
| --- | --- |
| Windows desktop | Window binding, templates and local detection. OCR is optional. |
| 2D and fixed cameras | The included arena tests evasion with simulated input. Each new UI needs its own observations and checks. |
| Free-camera 3D | The synthetic arena exercises yaw, pitch and movement. Real camera sensitivity, capture latency and game compatibility need local validation. |
| Controllers | Virtual gamepad support is planned. |
| Protected software | User-mode APIs only. No kernel drivers, process memory reads or anti-cheat bypasses. |

Use only where automation is permitted, such as your own offline or LAN test environments. See [security and reporting](SECURITY.md).

## Meet Koyori (Original Character)

<p align="center">
  <img src="docs/assets/koyori_wip_jacket.png" alt="Koyori jacket study" width="38%">
  <img src="docs/assets/koyori_wip_outfit.png" alt="Koyori outfit study" width="38%">
</p>

The author drew these two works in progress. **© 2026 AkatuRegumi, All Rights Reserved**. The character designs, line art and visual identity are excluded from the [Apache-2.0 code license](LICENSE). See the [artwork notice](docs/assets/ART_LICENSE.md).

[Contributing](CONTRIBUTING.md) · [Run the Windows checks](.github/workflows/ci-windows.yml)
