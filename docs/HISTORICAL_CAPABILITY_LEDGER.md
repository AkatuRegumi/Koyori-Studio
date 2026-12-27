# Automation Studio Historical Capability Ledger

This file is an immutable historical evidence index. It is not the current roadmap, current handoff, current release marker source, or a runtime capability switch.

Historical release headings, metadata-hygiene markers, and old hotfix evidence belong in `automation_studio/historical_capability_ledger.py`. Current living documents only carry the current release identity, current baseline, current safety domain, next allowed step, and active red lines.

Rules:

```text
historical evidence != current release identity
historical evidence != feature enablement
current living docs != historical database
CURRENT_RELEASE_MARKERS != durable historical feature truth
```

The machine-readable source of truth is:

```text
automation_studio/historical_capability_ledger.py
schema=historical_capability_ledger_v0_1
contract=historical_capability_ledger_semantic_evidence_not_current_release_identity_v0_1
```

Runtime and feature correctness remain proven by stable schemas, contracts, validators, receipts, CLI registration, runtime payloads, and safety flags.


## Current promotion candidate: explicit WGC product admission

```text
capability_id=v4244_explicit_wgc_window_capture_product_promotion
first_proven_version=V4.244.0
status=focused_user_pass_full_regression_deferred
predecessor_evidence=V4.242 explicit WGC product bridge + V4.243 ABBA/lifecycle/full-regression seal
product_delta=durable normal-product explicit backend admission
provider_ids=wgc_window|mss_window_client
automatic_backend_selection=False
fallback=False
unique_runner=True
real_input=False
```


## Current candidate: approved ModelResource metadata binding through existing ObserverProfile

```text
capability_id=v4245_approved_model_resource_observer_profile_binding
first_proven_version=V4.245.0
status=current_candidate_pending_user_seal
predecessor_state=V4.244 user real focused PASS; combined full regression deferred
product_delta=existing ObserverProfile resource reference + explicit approved ModelResource metadata binding
compiled_fields=observer_profile_id|model_resource_id|model_role|scope|approval_status|resource_revision
model_file_opened=False
model_loaded=False
model_inference=False
unique_runner_model_consumption=False
running_observer_integration=False
real_input=False
```
