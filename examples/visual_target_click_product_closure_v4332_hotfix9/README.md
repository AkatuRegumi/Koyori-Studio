# Visual Target Click Product Closure Candidate

This folder contains one **normal Saved Blueprint v2** product candidate and its saved child definition.

The candidate was materialized through the same authoring operations that the UI exposes:

```text
16-node visual-target graph
→ dependency-closed Copy
→ Paste into a blank parent
→ Start.success → pasted Gate.exec_in
→ canonical selected-graph Extraction
→ Save / close / reopen
→ standard compiler
```

It does not add a dedicated runtime operation, Runner, Provider workflow or hard-coded action coordinate.

## Files

```text
root.blueprint_v2.json
modules/visual_target_click_closure.blueprint_v2.json
```

The external target surface is launched with:

```text
python -m automation_studio.visual_target_click_product_surface
```

Window identity:

```text
Title: Automation Studio Visual Target Click Closure Surface
Process: python.exe
```

Target colour:

```text
RGB 32, 92, 255
```

Expected product result:

```text
observer matched=true
fresh SceneState
valid ActionTarget
2 mouse clicks ISSUED
bounded Gate completed
terminal Result / Receipt exactly once
held keys=[]
held mouse buttons=[]
InputOwnership clean
Python FrameLease=0
Native Surface outstanding=0
```

The target surface is pixel-only from Automation Studio's perspective. It exposes no coordinate callback, DOM API, IPC success flag or hidden execution interface. It writes external ground truth only to:

```text
runs/latest/visual_target_click_product_surface_ground_truth.json
```

Run `run_visual_target_click_product_closure_candidate_keep_open.bat`. The gate now waits until the exact native WindowBinding resolves and then launches a new normal Automation Studio window with `root.blueprint_v2.json` passed explicitly through `automation_studio.ui_qt.app --project`. This prevents an older workspace tab or a temporary pytest Blueprint from becoming the active run document. Keep the target surface visible, enable real test mode in the newly launched **Visual Target Click Product Closure** window, and use its normal Run button.


## Hotfix3 — Hierarchical live-policy resolution

The normal product root is intentionally thin and owns no local resources. Its
canonical child owns the supervised desktop I/O policy and the remaining capture,
observer and output resources. Application live admission now resolves the effective
canonical hierarchical resource graph—the same namespaced composition used by the
standard compiler—instead of incorrectly scanning only `root.resources`. Missing or
multiple effective policy families continue to fail closed.
