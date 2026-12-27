# Automation Studio Control Observatory

All three observatories are external pixel-only targets. Automation Studio must run them only through:

```text
normal Qt → Saved Blueprint v2 → canonical application/product service → unique Runner
```

The HTML pages record ground truth locally after the run. They never provide DOM coordinates, JavaScript callbacks or a hidden target API to Automation Studio.

## 1. GameControlProfile mapping

```text
Target:    examples/control_observatory_game_profile_v4332_hotfix9.html
Blueprint: examples/control_observatory_game_profile_v4332_hotfix9.blueprint_v2.json
```

Open the target in one browser window, click the page once, then validate/compile the Blueprint, switch `实测` on and use the normal Run button.

The Blueprint verifies ten semantic actions. `attack` is intentionally remapped to physical key `K`; `J` is treated as an error by the target page.

The ten verified actions share one authoritative `scene_state_source`; each controller task performs its own pre-check and post-action observation through the same materialized capture provider.

## 2. Mouse reaction — 50 rounds

```text
Target:    examples/control_observatory_mouse_reaction_v4332_hotfix9.html
Blueprint: examples/control_observatory_mouse_reaction_v4332_hotfix9.blueprint_v2.json
```

Click `Start benchmark` on the page. The eight-second countdown gives time to return to Automation Studio and use the normal Qt Run entry. The page alternates red waiting state and a blue target, then turns cyan when all 50 rounds complete.

## 3. Mouse accuracy and throughput — 60 seconds

```text
Target:    examples/control_observatory_mouse_accuracy_v4332_hotfix9.html
Blueprint: examples/control_observatory_mouse_accuracy_v4332_hotfix9.blueprint_v2.json
```

The first green `START` target begins the timed run automatically. Default query parameters are:

```text
?duration=60&size=64&ttl=1500&seed=433209
```

Useful additional passes:

```text
?duration=60&size=40&ttl=1500&seed=433209
?duration=60&size=24&ttl=1500&seed=433209
```

At completion, the page turns blue and shows hit count, hits/minute, latency percentiles, center error, stale clicks and duplicate clicks. Use `Download JSON` or `Copy report JSON` after the run.

Post-run validation only:

```text
python -m automation_studio.control_observatory_report <downloaded-report.json>
```

This command summarizes external ground truth only. It has no execution authority and is not a product run path.
