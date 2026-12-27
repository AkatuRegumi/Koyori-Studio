# Phase 10 Visual Strategy Arena

This is the second independent Phase 10 Strategy Memory validation asset.

It is a normal Saved Blueprint v2. The visual path is expressed entirely through the Blueprint's `orchestrator.scene_state_source` perception profile:

- blue RGB region -> `farm_signal`
- green RGB region -> `harvest_signal`
- red RGB region -> `emergency_signal`

The strategy-memory namespace is **not** derived from the window title, RGB values, HTML name, coordinates, or test path. It is the explicit Saved Blueprint scope:

```text
saved_blueprint:phase10_visual_strategy_arena:v1
```

The expected cross-run behavior is:

```text
fresh visual scene: farm + harvest
empty memory -> harvest wins by baseline utility 50 > 40
verified harvest failure -> terminal CAS commit
next fresh run -> harvest gets bounded negative utility delta -> farm wins
fresh visual scene adds emergency -> emergency priority 300 wins regardless of memory
fresh visual scene removes emergency -> normal farm/harvest arbitration resumes
```

This asset does not add `FarmExecutor`, `HarvestExecutor`, or `EmergencyExecutor`. All three use the same generic dry-run dispatch contract. Memory is allowed to change soft utility only; priority, deadline, freshness, generation, target identity, Final Admission, and InputOwnership remain outside memory authority.

`visual_strategy_arena.html` is a self-owned visual reference surface for later WGC/manual product checks. The focused regression uses an external SceneState provider so it stays deterministic and does not require a browser or native capture host.
