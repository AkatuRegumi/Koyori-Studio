# Contributing to Koyori

Thank you for your interest in contributing to **Koyori**!

All contributions submitted to this repository are licensed under the **Apache License, Version 2.0** (see [LICENSE](LICENSE)).

---

## Core Engineering Principles

1. **Single Canonical Execution Spine**
   - Every executable workflow must flow through:
     `Saved Blueprint v2 → Canonical Validator & Compiler → RuntimePlan → Unique Runner → Services/Executor/Controller → Result/Receipt`
   - Do not instantiate `RuntimePlanRunner`, `InputService`, or `CaptureService` directly inside UI shells or bypass final admission.
2. **No Defensive Bloat or Fragmented Wrapper Files**
   - Place changes inside the existing responsible Owner module rather than creating one-off `*_bridge.py` / `*_gate.py` / `*_projection.py` files.
   - Do not add speculative fallbacks, silent retries, or hardcoded game/coordinate special cases into core product code.
3. **Causal Evidence Over Assumptions**
   - Execution completion (`ok=True`) is never equivalent to verified effect. Preserve the strict distinction between `VERIFIED`, `REJECTED`, `UNVERIFIED`, and `UNKNOWN`.
4. **Zero-Copyright Assets & Clean Dependencies**
   - Never commit commercial game screenshots, copyrighted sprites/models, API keys, personal absolute paths, or AGPL/GPL vendored code into the repository.

---

## Verification Before Opening a Pull Request

Run the official Architecture Guard and focused tests locally on Windows (PowerShell):

```powershell
.\.venv\Scripts\python.exe -B main.py architecture-guard --root .
$env:QT_QPA_PLATFORM='offscreen'
.\.venv\Scripts\python.exe -B -m pytest tests/test_boss_mechanic_evasion_and_arena_demo.py tests/test_companion_soul_loop_blueprint_draft_and_reuse.py -q --basetemp=runs/pytest_pr_check
```

`architecture-guard` must report `errors=0 warnings=0`.
