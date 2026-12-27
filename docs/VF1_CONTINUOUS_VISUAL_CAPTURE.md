# VF1 — scoped continuous capture, separate low-frequency perception

Branch `codex/gtw-video-foundation`, baseline `55d48e84b476ac3d27345defd9b16cbac97416dc`.

The original authorized 1600×900 WGC measurement received 216 unique frames in
60.015 seconds: capture-timestamp rate 3.574 FPS, median interval 281 ms, no
publication gaps. The Resident loop waited at least 250 ms **after** perception.
The earlier NVENC synthetic probe is encoder evidence only, not live video proof.

VF1 adds finite continuous demand to the existing CaptureBackendV2Session. Its
one serialized provider publishes real frames to the existing latest-only
FrameBus and shared plane. UnifiedPerception consumes a pinned capture produced
after its observation request. Its original low-frequency interval is unchanged.
AuthoritativeVisualHandoff publishes the matching descriptor with the pixels;
slower SceneState commits keep their own frame/time identity for overlays and
cannot overwrite newer visual publications. No per-frame SceneState is invented.

The existing authenticated subscribe operation accepts optional `continuous_fps`
and `duration_s`. Limits are 1–30 FPS, at most 120 seconds, four consumers, 16 MiB
per CPU frame, no frame queue. Repeating an ID does not extend its deadline. The
existing WindowTarget lease is revalidated before and after capture; the existing
DeviceHealthBodyService admits/revokes work from its committed samples. There is
no per-frame hardware probe. Expiry, unsubscribe, source change, health rejection,
device failure, continuity loss, shutdown and application-run handoff revoke the
scope. Its subscription is removed; unrelated Live subscribers remain authorized.
There is no second WGC session, capture provider, observation owner or scheduler.

GPU-only surfaces cannot enter this CPU plane. They fail explicitly and retain
the existing native release/quarantine contract. The native GPU host is not built
or live-validated in this checkout. No VF2 encoding or video UI is implemented.

Focused compatibility also exposed a GTW1 recording cancellation race: a second
cancel could change ABORTED back to ABORTING before `done` was signalled. The
existing recorder now fences its terminal states; a deterministic timing test
preserves the original cleanup assertion. No Dataset or recording format changes.

## Deterministic gate

Run `tools\run_vf1_continuous_visual_focused_keep_open.bat`. It compiles 17 files,
runs 97 explicit VF1/GTW1/GTW2/capture/Resident predecessor test files, checks
Architecture Guard 0/0 and `git diff --check`. OS boundaries are recorded and Qt
is offscreen. No real input, Full Regression or Astra is run.

Executed in this checkout: **1039 passed in 201.39s**, compile **15 PASS**,
Architecture Guard **0 errors / 0 warnings**, diff check **PASS**, BAT **4/4 PASS**.

Measurement error repair: **71 passed in 10.35s** across VF1, visual-demand pause,
Windows target recovery and the read-only Live client; compile **2 PASS**,
Architecture Guard **0 errors / 0 warnings**. Five new cases cover an immediate
admission/capture failure with zero elapsed time, cleanup/connection failures,
positive elapsed rate calculation and an old Resident. Zero elapsed rates and
missing counters remain unavailable; no minimum duration or guessed FPS is used.
Failures retain their original reason and are saved to the unique JSON report.
The read-only check of PID 54520 found no `continuous_visual` capability; the
measurement now reports this before subscribing and directs the user to restart
Resident from this checkout. This diagnostic check is not a 60-second live test.

## Continuous provenance repair

User-reported Windows 10-second evidence after Resident restart: producer
**23.26 FPS**, SceneState **3.09 cycles/s**, measurement **0 eligible frames**,
Gameplay Live displaying the real game, shared drops **0**. The descriptor adapter
discarded `continuous_visual`; serialization omitted it. Earlier tests checked
pixels/leases but not the measurement's eligibility. Their slow-observer test
used the incoming raw metadata branch, so it missed the converted latest marker.

The Capture Owner now sets a strict boolean `FrameSnapshot.continuous_visual`
only after existing scoped admission, lease/generation/health and timestamp
checks. Its FrameManifest carries the typed field; arbitrary provider metadata
does not set it. VisualFrameDescriptor validates and carries this field; the
projection serializes the same boolean into its frame and compatible metadata.
This is provenance within the existing trusted writer path, not a signature or
an external caller's grant of authority. Older low-frequency semantic results
may retain their own frame/time but cannot overwrite newer continuous visuals;
incompatible target/lease lineage cannot contribute those overlays.

The existing measurement keeps strict continuous and post-start timestamp
eligibility. It reports poll reasons, successful-but-ineligible reads and counter
deltas from producer/FrameBus, shared plane, projection and consumer. Descriptor
failure remains separate from successful pixel publication and keeps its reason.
No eligible frames is a failed measurement, never silent completion. Missing
optional sensor diagnostics are recorded as unavailable; the Resident's existing
health admission/revocation guard remains mandatory.

Cross-layer tests exercise real control, Capture Owner, FrameManifest, projection,
shared-memory pixels and the measurement for two recorded OS window families.
They also reproduce lost-marker, absent-pixel-ref and descriptor-rejection edges,
reject foreign leases/targets, retain old semantic timestamps and release local
pixel references. OS boundaries are deterministic; this is not Windows acceptance.

Executed repair gate: **1050 passed in 177.01s / 97 test files**, compile
**17 PASS**, Architecture Guard **0 errors / 0 warnings**, diff **PASS**, BAT
**4/4 PASS**. The six new cases reach the measurement through the formal source
chain; no assertion or input/lease/freshness admission was relaxed.

## Short Windows acceptance

1. Load this repair in Resident from this checkout. Keep the explicitly authorized
   window bound in Home and existing Live open.
2. Run `tools\run_vf1_authorized_continuous_visual_keep_open.bat`. It reads the
   existing authorized shared frames for **10 seconds, one window** and reports actual unique
   frames, timestamp FPS, publication gaps, AI cadence, producer/backpressure
   counters, copy/publish cost, process CPU and formal device GPU/RAM facts.

Metadata-only raw results go to a new uniquely named file under
`runs/vf1_continuous_visual/`; no pixels or recordings are saved. Ctrl+C releases
the consumer. A source/lease/epoch change terminates that measurement, rather than
combining unrelated frames. Consumer gaps mean overwritten latest frames, not
fabricated capture failures. Producer FPS is separately reported. Payload MiB/s
is a throughput estimate, not measured physical memory-bus bandwidth. Missing
sensor metrics remain unavailable; they are never replaced by guessed values.

**SOURCE / FOCUSED CANDIDATE; USER-LIVE PENDING.** The pre-VF1 3.574 FPS result
must not be relabelled as a result of this implementation. Only actual live
authorized source measurements can establish sustained improvement and resource
limits. The short check verifies this consumer repair; it does not require two
60-second runs. Test green does not prove Windows 30 FPS or allow VF2 graduation.
