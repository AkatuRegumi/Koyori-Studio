# Problem Resolution Policy / No Self-Deception Fix Mode

This project-wide policy exists because Automation Studio must fix root causes instead of hiding failed gates. It applies to every future bug fix, hotfix, recovery path, release contract, report-only guard, sidecar reader, and package handoff.

## Required clauses

- reproduce_before_repair: every non-trivial fix must start from a reproduced failure, a pasted user log, a focused regression, or a deterministic self-test that captures the failure mode.
- preserve_failure_evidence: failed gates, failed checks, failed sidecar states, and bad source states must remain visible in reports. Do not turn a failed source into success without preserving the failure evidence.
- root_cause_required: fixes must state the actual cause, not only the symptom.
- no_bypass_as_fix: do not treat a bypass, skipped check, weakened assertion, or hidden error as a fix.
- no_success_by_suppression: Do not hide a failing gate by weakening the gate.
- fail_closed_on_untrusted_source: stale, missing, inconsistent, or non-ready upstream artifacts must fail closed unless an explicit recovery mode is selected.
- require_sidecar_is_read_only: --require-* means read and verify; it must not rewrite upstream artifacts.
- materialize_current_layer_only: --materialize-* may only write the current command layer by default.
- upstream_recovery_must_be_explicit: Upstream recovery must be explicit, auditable, and marked as recovery_performed=True.
- source_authority_must_be_declared: every report that reads prior evidence must declare whether the authority is existing_sidecar, generated_selftest_artifact, recovered_sidecar, or live_input.
- hotfix_must_include_regression_test: every hotfix must add or update a focused test for the reproduced failure.
- repair_scope_must_be_declared: every fix must say what was changed and what was intentionally not changed.
- runner_runtime_mutation_requires_phase_contract: Runner, RuntimePlan, FrameBus publish, DetectionBus publish, runtime adapter registration, real capture, and real input may only change under an explicit phase contract.
- handoff_must_record_unresolved_risk: handoff files must record unresolved risk, incomplete validation, and any recovery behavior left in the tree.

## Sidecar rules

1. Resolve only finds the result directory or source artifact.
2. Read only loads and verifies existing sidecars.
3. Materialize writes only the current command layer sidecar.
4. Recover is a separate, explicit, auditable action. It must not happen as a hidden side effect of --require-*.
5. A report may accept a recovered artifact only when recovery_performed=True and the recovery source chain is recorded.

## Repair rules

A fix is acceptable only when it keeps the failure observable, explains why the old behavior failed, and adds a focused regression that would have failed before the fix.

A fix is not acceptable when it merely changes the expected output, disables the failing gate, silently rewrites upstream state, treats stale artifacts as ready, or masks the error by reporting OK while failed gates are present.

## Current release purpose

V4.36.185 promotes this policy from an ad-hoc discussion into a project-wide contract and report-only guard. It does not publish FrameBus, register runtime adapters, alter RuntimePlan, touch Runner, perform capture, or perform input.



## V4.40.13 Current Release Marker

```text
current_baseline=V4.40.13
first_readonly_real_smoke_v440_live_boundary_admission_controlled_probe_manual_dryrun_attempt=True
no_bypass_as_fix=True
materialize_current_layer_only=True
```

## V4.40.12 Current Release Marker

```text
current_baseline=V4.40.12
first_readonly_real_smoke_v440_live_boundary_admission_controlled_probe_manual_dryrun_preflight_bundle=True
no_bypass_as_fix=True
materialize_current_layer_only=True
```

## V4.40.1 Current Release Marker

```text
current_baseline=V4.40.1
first_readonly_real_smoke_v440_noop_live_bus_probe_dryrun_candidate=True
no_bypass_as_fix=True
materialize_current_layer_only=True
```


## V4.40.9 Current Release Marker

```text
current_baseline=V4.40.9
first_readonly_real_smoke_v440_live_boundary_admission_guard_section_closure=True
no_bypass_as_fix=True
materialize_current_layer_only=True
```
