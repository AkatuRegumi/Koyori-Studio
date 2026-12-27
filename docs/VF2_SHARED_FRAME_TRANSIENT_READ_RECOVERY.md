# VF2 — bounded recovery of transient shared-frame reads

Base: `1394ac2f66082e2abf056ee9a79e7050debfcd41` (GTW3).
Branch: `fix/vf2-shared-frame-transient-read-recovery`.
**VF2 USER-LIVE FAILED** until the user's real three-minute recording, Save,
Replay/reopen and teaching check succeeds. Deterministic tests are not Windows
long-duration acceptance. GTW3 authoring remains unchanged.

## Root causes and existing product chain

The fixed double-buffer reader correctly rejected an in-progress/overwritten
slot with `DATA_PLANE_SLOT_STALE_OR_BUSY`. Two consumers incorrectly treated it
as a terminal event: `AuthoritativeVideoRecording._consume()` and Gameplay's
`poll_live_canvas()` → `abort_recording()`. Fixing only the encoder consumer
would still leave the UI capable of aborting a healthy recording.

The same reader reason also covered a size mismatch at an unchanged even
commit. That is a malformed contract, not normal backpressure. A separate
reproduction found that an already-attached reader accepted a foreign
Generation for the same shared-memory name (`READ_OK` before repair).
The Live client's unchanged-publication shortcut could hide this discrepancy.

The existing chain is retained: WindowTarget/Lease → canonical Capture Session
→ FrameBus → bounded shared plane → authoritative Visual Projection → Live
client → bounded video queue → H.264 writer → transactional AnnotationProject
Store → existing Replay. No second capture producer, Runner, input chain,
Dataset Store, scheduler or recording protocol is introduced.

## Read / termination contract

The formal reader supplies a typed contention result, retained by the Live
client. No arbitrary error string or external metadata grants retry permission.

| Read condition | Outcome |
| --- | --- |
| Odd slot commit | transient `busy`; no usable pixels |
| Newer even commit than the reference | transient `overwritten`; no usable pixels |
| Commit changes / becomes odd during copy | transient `changed_during_copy`; discard scratch bytes |
| Invalid even-commit size (including a newer slot), or regressed commit | terminal `DATA_PLANE_SLOT_INVALID` |
| Malformed reference, incompatible plane identity/layout, missing plane | terminal rejection |

The client compares the reference against the current Owner's plane metadata
before stale/unchanged shortcuts. The existing reader rejects a Generation
change under an already-attached identical name. A genuinely new plane name
can be attached only through a newly read formal projection and plane contract;
the recording's exact Owner/source/target lineage still must match.

Video checks the current WindowTarget each poll, retains Owner health checks,
and compares projection source/epoch/generations even when there are no pixels.
Only reader-proven slot races, unchanged publications or stale pixels from the
same still-authorized source can wait. Stale pixels are not encoded. Each wait
backs off 5ms and fetches a new authoritative snapshot; the failed PayloadRef
is not cached as a usable image. Missing/malformed projections, foreign source,
revoked target/Lease/Owner, encoder failure and rejected renewal still terminate.

Three monotonic seconds without a newly qualified frame terminate with
`VIDEO_NO_FRESH_PROGRESS` and the last read reason. Failed/old/non-continuous
frames do not reset progress, increment received frames or invent PTS. Encoder
queue drops remain separate from successful unique reads. No frame duplication
or higher AI inference cadence is used. Gameplay clears old visual references
and disables Freeze during a failed UI read, while the video consumer retains
its own bounded terminal checks.

## Renewal and recovery

No renewal architecture change was required. The recorder requests at most
120 seconds per lease and renews the same Consumer every 60 seconds. The
existing Resident → environment → Capture Session chain rechecks original
WindowTarget Lease, lifecycle and health guard; expiry is clamped to the fixed
Session deadline. Expired/revoked requests cannot be resurrected by renewal or
repeated subscription. Rejected renewal preserves its exact reason, with an
explicit `VIDEO_RENEWAL_REJECTED` context.

Tests accelerate the Owner lease clock under its existing capture lock, so the
producer never uses that artificial clock. They prove renewal past 120 seconds,
final deadline rejection and the actual recorder's Resident RPC / same Consumer
path. They do not claim any physical recording duration or measured Windows FPS.

Closed MP4 segments retain the existing source/timestamp/hash journal. Aborted
recordings are not committed automatically. Explicit recovery continues through
the existing Store, labelled `recovered_partial` with the interruption reason.
Only writer-owned temporary names are removed; unrelated user files remain.
Recovery presentation uses the recovered asset's actual frame/FPS/byte counts.

## Diagnostics and one Windows acceptance

Gameplay retains diagnostics after Save or failure: successful qualified reads,
typed shared-slot contention attempts / overwritten-reference attempts,
publication sequence gaps, encoding queue drops, file/staging bytes, codec,
actual PTS FPS and completed renewals. These are distinct counts; contention
attempts are not an invented dropped-frame count. Raw Producer counters are
sampled from the actual Owner and explicitly scoped to the **Capture Session
lifetime**, not falsely presented as this recording's exact total. Detailed
poll reasons, abort discards, copy cost, health, SceneState count and exact
terminal reason remain available in diagnostics. User-facing failures have a
plain Chinese explanation. Saved assets retain the recorder's counters.

One concentrated Windows check, after restarting the current checkout:

1. Bind the real DNF window in Home; open Gameplay Live.
2. Explicitly choose a Dataset destination and H.264 quality/duration. Start
   continuous video and record approximately **three minutes**, beyond 120s.
3. Stop and Save; verify complete Save (not a partial recovery), then automatic
   Replay. Seek, step frames, reopen, and save a GTW2 teaching annotation.
4. Report the recording's **actual PTS FPS, codec, MP4 size, frame count,
   renewals, shared-slot contentions/overwrites, queue drops and Save result**.
   Source switching/revocation must still stop the recording.

Focused entry: `tools/run_vf2_shared_frame_transient_read_recovery_keep_open.bat`.
No Full Regression, real game input or Astra is part of this repair gate.

## Validation

Final unified focused gate (2026-10-12): **348 passed in 112.75s**, 17 test
files, including **27 repair regressions** and the GTW3 candidate regressions.
Changed-source compile: **5 files PASS** (PyAV 16.1.0). Architecture Guard:
**0 errors / 0 warnings**. Git diff check PASS. BAT **4/4 PASS**, exit 0.

The new regressions use two independently bound recorded OS window sources
and resolutions, actual shared memory and formal Resident/control contracts:
odd commit, real producer slot overwrite, torn copy, structural/Generation
rejection, three-second no-progress stop, exact-source fencing, same-HWND new
Lease, explicit segment recovery, actual H.264/Store/Replay, the normal Qt
record/save controls, original Owner renewal/deadline and the video consumer's
same-ID Resident RPC renewal. Source/encoding test resources live in temporary
directories; imported fixture helpers are Git-tracked. No ignored local asset
is a hidden prerequisite. Clock acceleration applies only to deterministic
budget checks and does not fabricate media PTS or physical duration.

**SOURCE / FOCUSED REPAIR CANDIDATE**. GTW3 source, Capture Owner / renewal
implementation, SceneState/Runner/Input contracts, APP_VERSION and historical
failure evidence remain unchanged. No Full Regression, real OS input or Astra
was run. Staged source identity and cached diff checks precede Git delivery.
Windows three-minute acceptance remains **USER-LIVE FAILED**.

## Follow-up: continuous Owner termination near the first segment (2026-10-12)

Follow-up base: `6d4c9f3b426c0800c34b29b38b21826ff9e3386d`, same repair branch.
The user's Windows run encoded 661 frames with NVENC, reported 21.36 PTS FPS,
663 successful reads, zero slot contention, two queue drops and no renewal.
These are user-local facts, not measurements from the deterministic tests.

Read-only inspection of the supplied recovery directory confirmed two valid
closed H.264 segments: 644 frames through 29.969s and 17 frames from 30.000s
through 30.906s; both have matching packet PTS/counts, verified hashes and decode.
The recorded media is 1280x800. No recovery file or video was changed, copied,
committed or automatically admitted. The first segment did finish and recording
continued into the next; this alone cannot rule out Windows load during closure.

The running old Resident's formal snapshot had 733 lifetime continuous frames,
empty demands and `CONTINUOUS_VISUAL_RELEASED`. The original journal contained
only source/encoder/segments, with no termination diagnostics. Although a later
snapshot had a different capture size/generation under the same Profile, Lease
and SceneSession, the user confirmed no size change during this failed run.
That later state is **not evidence of the cause at 32 seconds**. The original
first cause was erased; neither 120s expiry, Health, WGC, nor segmentation can
honestly be selected as this incident's proven trigger from these old facts.

Direct source defects reproduced and repaired:

- Capture Session stored a single last-request guard/callback for all demands.
  Expiring/releasing that consumer could leave its guard on surviving scopes,
  or use its callback for a different consumer. Each existing demand now retains
  its original guard and revoke callback. All live guards are checked before
  and after capture; a real source/Health rejection still stops the Owner.
- Last release decided that demands were empty, dropped its lock and stopped
  the worker. A new request could be admitted before the older stop cleared it.
  Stop is now signalled atomically with last release, and admission remains
  fenced until its join/cleanup completes. No new producer or keepalive exists.
- Worker cleanup emptied demands; later unknown/UI unsubscribe called stop and
  replaced the original reason. The Owner now commits its first terminal cause
  before cleanup, including operation, original reason, CaptureEvent, exact
  guard decision, source generations and demands. Unknown release is a no-op.
  A real expiry during an in-flight capture is reported as expiry, separately
  from an explicit stop. Guard exceptions remain terminal, not retriable.

The existing Owner also retains at most 64 demand transitions: creation,
expiration, renewal/rejection, release and revocation with monotonic times and
the unchanged lease/session budgets. Same-ID renewals still use the original
guard, each lease is at most 120s, and expiry is clamped to the final Session
deadline. No timer/lease budget was relaxed. Resident guard diagnostics retain
the exact WindowTarget Lease and SceneSession/lifecycle context. Closing or
replacing that session preserves one bounded closed-session diagnostic snapshot;
it grants no permission to resurrect an old source.

Recorder reads these facts through the existing authenticated Resident control
path and matches the cause to its own Consumer ID. Recorder-first failure is
recorded separately: target validation may abort before the Owner's next capture,
so its later normal unsubscribe must not be relabelled as the original failure.
Aborts no longer replace an earlier error. UI displays original codes and the
first Owner/operation alongside the Chinese explanation. Tooltip diagnostics
include admission decisions, lifecycle/Lease/generations and demand history.

Encoding only adds bounded timing observations (last 32 operations): segment
open, close/flush, fsync, validation, hash, recovery journal commit and total close
time. These callbacks cannot control capture. Failure diagnostics are appended
atomically to the existing writer-owned recovery journal. Closed segment hashes,
source/PTS evidence, explicit Store recovery and `recovered_partial` remain the
admission contract; diagnostics are **not a new authority or recovery proof**.

Final follow-up gate: **447 passed in 184.28s**, 20 test files, including
**14 new Owner/termination regressions**. Changed-source compile **5 PASS**,
Architecture Guard **0 errors / 0 warnings**, diff check PASS, BAT **4/4 PASS**.
The two new segment tests wait over 30 real monotonic seconds each through the
actual Resident/shared-plane/encoder/Store/Replay chain with recorded native OS
boundaries and different windows/resolutions. They check continued fresh reads,
active demand, zero premature renewal, saved media and random Replay seeks.
Tests also prove per-consumer expiry/callback isolation, last-release admission
fencing, first-cause preservation through later cleanup/captures, real source,
Health and Resident revocation, durable recovery diagnostics and partial recovery.
Existing controlled-clock >120s renewal/deadline and GTW3 tests remain included.
None of this is a Windows long-duration or NVENC load acceptance result.

Use the **same** focused BAT; there is no additional test runtime or capture CLI.
Windows acceptance remains one concentrated check after restarting this checkout:
bind the intended real window, record H.264 for approximately three minutes,
Stop/Save, Replay seek/step/reopen, then save GTW2 teaching. Record codec, real PTS
FPS, bytes, renewals, slot contention, queue drops and complete Save. If it stops,
the label exposes the original reason and `recovery.json` retains the Owner/
Recorder first causes, demand history and segment timings for precise review.
**VF2 USER-LIVE FAILED** until the real >120s complete recording succeeds.

## Follow-up: original capture timestamp and non-new-frame lifecycle

Base: `90cca569707c1e72ac5120a5070965ddad5ff77c`, same repair branch.
The user's next Windows NVENC recording stopped at 14.3s / 336 encoded frames,
24.99 PTS FPS, zero slot contention, zero queue drops and zero renewals.
The supplied recovery journal now proves the first cause:
`CaptureBackendV2Session / capture / CONTINUOUS_VISUAL_TIMESTAMP_NOT_NEW`.
Its post-capture guard admitted the original Lease, same SceneSession, unchanged
generations and fresh HEALTHY coverage; the 120s demand still had time remaining.
This is a producer timestamp defect, independently of segmentation/renewal.
The original user recovery files were read only and preserved.

Direct source chain and root cause:

1. WGC stamps the returned `FrameSnapshot.captured_at_monotonic` and source
   sequence from its request-matched raw callback. Its metadata diagnostic alias
   is `source_frame_captured_at_monotonic`, not `captured_at_monotonic`.
2. `CaptureSourceProviderAdapter` rebuilt the FrameSnapshot without retaining
   the typed capture time. The adapter now preserves the original field, without
   inventing a timestamp for older timestamp-less test/provider objects.
3. Capture Owner read only `metadata.captured_at_monotonic`; when absent it
   substituted capture request start. Local Python 3.11 clock inspection reports
   `GetTickCount64`, resolution 0.015625s. Separate request starts can share a
   tick. The old <= check then terminated the worker instead of representing
   no new timestamp evidence. Provider numeric metadata was also silently
   clamped with `min(now, timestamp)`, concealing a future/foreign clock.

Continuous mode now validates the typed original timestamp, with existing
numeric metadata-only provider compatibility. It never substitutes request start
or clamps the value. Diagnostics compare raw typed/metadata/source-alias time,
source sequence, request start, Owner read time, previous source/published time,
clock resolution and generations. One bounded first anomaly is retained per
continuous scope; a terminal CaptureEvent carries its own structured facts.
No raw pixel/frame history or growing timestamp log is added. The ordinary
pull-mode admission implementation is outside this focused repair and unchanged.

After the existing source/Lease/generation/health checks, equal valid timestamps
(including distinct source sequences within the same clock tick) produce
`CaptureEvent(ok=True, event='capture_idle')`. They publish no pixels, acquire no
FrameLease, advance no continuous frame count and generate no fake PTS. Later
strictly newer provider evidence resumes the same producer. Sequence observation
is separate from publication: a dropped equal-time source frame is not encoded.
Time rollback, missing/invalid/non-finite time, contradictory fields, future
clock, regressed/missing/invalid source sequence, or the same sequence with a
different timestamp remain terminal. First-frame stale evidence is rejected.

Another existing boundary would still kill a loading transition: perception's
2s fresh-frame wait returned capture failure. It now keeps that bounded wait
and returns the already-defined empty capture-idle observation only while the
same Owner and guards remain admitted. It returns no old image/lease/targets;
OCR/YOLO and full frame inference are not run. No new SceneState owner is added.
The Capture Owner enforces **3 monotonic seconds without a successfully published
fresh frame**, in addition to Recorder's existing no-progress protection.
Repeated idle does not reset progress; scope expiry and all real revocations
still apply, and the existing cadence/backpressure bounds retry work.

The original `test_revocation_never_republishes_cached_frames[timestamp]` now
freezes the actual last successful provider timestamp and proves idle, no
publication/count advancement, later recovery and release. Its old producer
initializer was older than successful frames, so a separate regression retains
the genuine rollback rejection. No skip/xfail, artificial frame duplication or
test-name product branch is used.

Final gate: **484 passed in 195.72s**, 24 test files, including **13 new
timestamp/cross-layer cases**. Changed-source compile **5 PASS**, Architecture
Guard **0 errors / 0 warnings**, diff check PASS, existing BAT **4/4 PASS**.
Two independent windows/resolutions pass saved Blueprint/compiler materialization
→ real WGC provider with recorded native SDK boundary → canonical adapter/Owner
→ shared plane/projection/Live client → H.264 → existing Store → Replay.
Cases cover same-tick advancing sequences, cached loading across a real 2s
perception wait, safe resumed encoding with increasing PTS/no duplicate frames,
real 3s Owner timeout, and strict malformed clock/sequence rejection. Existing
30s segment, >120s controlled lease renewal, resource isolation and GTW3 tests
remain in the same gate. These are not real Windows long-duration/NVENC results.

After loading this repair, the only remaining user-live check is one approximately
three-minute authorized recording, Stop/Save, Replay seek/step/reopen and GTW2
teaching Save. Report real PTS FPS, codec, bytes, renewals and full Save; if it
stops, preserve the original code and recovery diagnostics. No pre-repair repeat
recording, Full Regression, real input, GPU host rewrite or GTW4 was requested.
**VF2 USER-LIVE FAILED** until that real >120s complete recording passes.
