# S1 supervised Windows Strategy Memory acceptance

This ordinary Saved Blueprint v2 uses the existing Compiler, unique Runner,
Native WGC/Observer, generic SemanticActionExecutor, verifier and terminal
Strategy Memory CAS. Each selected action uses the existing atomic executor's
single key pulse and its verifier; a Controller's unverified whole-task failure
is not upgraded into verified strategy experience. The self-owned window is a
controlled Windows scenario,
not a real-game graduation. Focused results do not guarantee a live result.

## Start an isolated session

From the repository root, choose a **new** directory for the first experiment:

```bat
run_phase10d_durable_strategy_restart_product_gate_keep_open.bat start "runs\s1-windows-live-01"
```

The helper starts the existing Resident process, target window and normal UI.
It does not run a Blueprint, enable real input or run tests. It isolates Strategy
Memory, BehaviorLearning, Resident state and reports under that session. No
memory/report is deleted; reuse the same directory for restart. With no arguments
the stable default is `runs\s1-windows-live`. Nonempty memory is retained and
may change the first selection; choose another directory for an empty baseline.

For the existing S1 acceptance, reuse `runs\s1-windows-live`; do not choose a new
directory or start with `start_koyori.bat` alone. That ordinary launcher does not
select an S1 session and may use the `%LOCALAPPDATA%` repository. Elevation does
not supply the missing session environment. Use this same session helper for
start/status/stop, including from an already elevated console when required by
the existing deployment. Before authorizing input, check `status` and the actual
Run diagnostics: the repository must resolve to
`runs\s1-windows-live\data\strategy_memory\verified_strategy_memory_v1.json`.
At revision 0 that file may not exist until the first accepted terminal commit.
Do not migrate/reset either repository to make the paths agree.

The Native WGC executable must already exist at
`native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe`.
After updating Native capture source, rebuild it with the existing
`build_native_wgc_gpu_surface_host_keep_open.bat` before starting a session;
the on-demand sampler and Python provider require the same QPC timestamp contract.
Keep the target uniquely identifiable; close an earlier target before starting.
Do not press F/H/E manually: they are the task's normal keyboard actions.

## Run once per explicit input authorization

In the product UI choose **运行 → 绑定窗口** and select
**Automation Studio Phase 10 Live Strategy Arena**. Check that the Resident-owned
WindowTarget is resolved to this current window; do not bind the Studio itself.
After restarting the target, bind its newly resolved window again.

Keep **Emergency OFF**. Before each run, inspect the selected target, explicitly
enable **输入实测**, click **▶ 运行** once, then turn input testing
OFF after completion. The helper supplies no input authorization.

`completed/ok=true` describes Blueprint control flow. Require the separately
displayed Effect Verification and terminal/CAS receipts for task success or
verified negative experience; a pre-input block or `EFFECT_UNKNOWN` is not
verified strategy failure. `PLAYER1_PHYSICAL_INPUT_TAKEOVER:mouse` is an automatic
cancellation reason from the existing physical-input monitor, not proof of a
manual Cancel click. After clicking Run, avoid physical input while it owns input;
retain the exact cancel event if this occurs without intentional takeover.

1. Empty memory: HARVEST (base utility 50) competes with FARM (40), both priority
   50. Real H produces an orange failure observation. Require fresh causal
   `REJECTED`, confirmed terminal release and committed negative episode;
   expected repository revision is `0 → 1`. A visible failure alone is insufficient.
2. Use the target's **Clear outcome** control or wait for its outcome to clear.
   Authorize one more run without changing the goal/scene. Existing memory should
   lower HARVEST to `50 - 25 = 25`, so FARM (40) is selected. Real F produces cyan
   success. Require `VERIFIED`, clean release and durable CAS; expected revision
   is `1 → 2`. The cleared outcome supplies a fresh unsatisfied pre-action state.
3. Save/check the evidence below. Close the **product UI and target**. Then stop
   this session's separate Resident and wait for its confirmed orderly shutdown:

   ```bat
   run_phase10d_durable_strategy_restart_product_gate_keep_open.bat stop "runs\s1-windows-live-01"
   ```

4. Start the **same** session again with the first command. Compare recorded
   Resident PID/host epoch before and after; merely reopening the UI is not proof
   of Resident restart. Repository status should still show revision 2. Authorize
   one run: the first new UI run should use restored experience to select FARM,
   without a forced strategy override. Compare the actual scores and receipts.

Optional hard-priority check: toggle Emergency ON, authorize one run and require
priority-300 EMERGENCY to win regardless of soft memory. Its normal real key E
clears the red signal. This checks priority admission, not automatic promotion.

## Evidence and rejection cases

After each run, request a status snapshot:

```bat
run_phase10d_durable_strategy_restart_product_gate_keep_open.bat status "runs\s1-windows-live-01"
```

- `session/evidence/<unique-id>/`: actual repository status (path, revision,
  state hash), Resident health or shutdown stdout, and each target launch's
  `surface.json`. These are existing producers' outputs, not replacement receipts.
- `session/reports/`: current UI reports plus per-Run-ID canonical evidence.
  Inspect the Debug Center's **Canonical Product Run result** JSON and its stored
  counterpart: Run ID, Candidate/Strategy ID, scope/set revision, fixed snapshot
  revision/hash, candidate base/memory/effective utility, dispatch/goal identities,
  fresh pre/post verifier evidence, terminal cleanup and final durable CAS.
- The generic strategy contract matches explicit Saved Blueprint scope, strategy
  set revision and strategy identity. Do not confuse this with legacy P6
  goal/environment-signature matching, or compare different-time snapshot hashes
  as if capture timestamps were identical.

For a pre-dispatch invalidation check, close this controlled target or use the
normal UI to unbind it, then request one run. Preserve the actual admission or
observation failure receipt and unchanged repository revision. A missing target
or pre-dispatch refusal is **not** proof of a post-dispatch UNKNOWN effect.
Restore the target and bind it normally before another authorized action.

For a post-dispatch UNKNOWN check, select **Close target after next task key
(UNKNOWN check)** on the controlled window, then explicitly authorize one run.
The target closes only after receiving that normal task key. It does not create
an UNKNOWN receipt: WGC/Observer and the existing verifier must report the actual
missing post-observation. Preserve that receipt and confirm the repository did
not advance. Reopen the target through the same session before another run.
If a decisive result was already observed instead, retain that actual verdict;
do not label it UNKNOWN or automatically repeat the action.

For cancellation, use the normal UI **取消** control during an authorized run
and inspect the actual terminal state. It must not create a verified episode or
advance repository revision. A cancellation arriving after completion is not
cancellation evidence. Unless an actual UNKNOWN receipt is obtained, keep that live check unverified;
do not infer UNKNOWN from screen occlusion or a visible failure.

Missing/stale observations, identity mismatches, unconfirmed input release and
CAS conflicts must not be relabeled verified negative experience. A causal
`REJECTED` outcome may be learned only when its dispatch attribution, normal
handled terminal outcome and release contracts are satisfied. If output differs,
retain the raw evidence and report the boundary; do not reset memory or infer
success from these expected steps.

This preparation covers one controlled native Windows scenario. The recording
focused tests separately cover two task families. Neither alone seals real-game
learning or supplies a second independent Windows-live scenario. The older
`run_phase10_live_wgc_strategy_learning_product_gate_keep_open.bat` resets its
test memory at launch and is not the restart-acceptance entry described here.
