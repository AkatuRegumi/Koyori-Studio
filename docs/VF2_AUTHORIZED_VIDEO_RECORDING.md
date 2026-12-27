# VF2 — authorized H.264 recording in Gameplay

Base: f84c6b1ac38cb2e0cdfacdd1953aa33fd04f44cb, independent
`codex/gtw-video-foundation` branch. VF1 user-confirmed Windows evidence is
219 unique frames / 10 seconds, 22.08 capture-timestamp FPS; producer ~22.94 FPS,
AI ~3.09 cycles/s, four publication layers 230 frames / zero rejection.
This remains distinct from a ten-minute VF2 video acceptance.

## Product chain

Home WindowTarget → existing Resident/Capture Owner → existing FrameBus / shared
plane / typed continuous visual projection → read-only Live Client → bounded
video consumer queue → PyAV/FFmpeg H.264 → closed MP4 segments → timestamp-
preserving final MP4 remux → existing AnnotationProjectStore transaction →
existing ReplayReviewSession / Gameplay canvas → existing GTW2 three-track human
teaching. Capture, Runner and input authority are unchanged. YOLO/OCR/SceneState
remain on the existing low-frequency loop.

Short capture demand still expires in at most 120 seconds. The authenticated
Resident control boundary now accepts a distinct bounded session deadline
(10/30/60 minute UI presets, default 30). The same consumer is explicitly renewed
every 60 seconds; an original source/lease/health guard is retained. Expired,
revoked or restarted sessions cannot be resurrected by renewal. Repeating Start
does not extend deadlines. No rotating consumer IDs or extra producer is used.

CPU RGB is copied from the existing shared plane. Default queue: three frames,
at most 48 MiB (four frames / 64 MiB hard maximum), plus the existing bounded
Live buffer and codec workspace. Software encoding uses two codec threads.
Latest-frame overwrites and full-queue drops are reported independently; no old
frames are duplicated. PTS use captured monotonic timestamps at microsecond
resolution, rather than the GUI timer or an assumed 30 FPS. No audio is captured.
H.264 yuv420p requires even dimensions; incompatible geometry is diagnosed,
never silently resized or substituted.

Installable optional dependency: `requirements_video_optional.txt` (PyAV 16.1.0
with bundled FFmpeg and NumPy). Normal non-video operation does not import the
codec. An actual encode/decode probe prefers NVIDIA NVENC. Failure is reported
and libx264 is itself encode/decode probed before fallback. Both failing aborts
before requesting capture. Mid-recording codec failure stops; there is no
silent codec switch, capture recreation or false success.
The existing Capture Owner's committed health admission is checked before even
the encoder probe. Revocation discards queued frames and closes only evidence
already encoded; it grants no permission to continue encoding the queue.

## Files, interruption and integrity

The explicit save-location UI retains the existing GTW1.2 three cases: append
to a verified Dataset with consent; create in an empty location at Save; or
confirm a unique child below an ordinary directory. No previous Project is used
implicitly. Existing images, annotations and teaching remain unchanged.

Thirty-second fragmented MP4 segments are closed, fsynced, checked and journaled
in one unique `.koyori-video-*` sibling staging directory. A process crash can
lose the unfinished segment; previously closed MP4 segments and their frame
indices remain independently recoverable. `recovery.json` declares the original
source, encoder, hashes and timestamp positions. After normal Stop, segments are
remuxed without re-encoding into one MP4; packet count/PTS and real decodability
are checked before the existing Dataset transaction publishes it. Partial or
failed recording never automatically publishes a successful Dataset.

After an in-process interruption, **显式保存已确认的视频片段 → Replay** asks for
consent, revalidates the closed segments and uses the same Store transaction.
It labels the result `recovered_partial`, retaining the interruption reason.
It requests no capture or input. After a process crash, closed MP4s and the
recovery journal remain on disk; this first version does not auto-discover or
auto-import them after restart. They must not be mistaken for an admitted asset.

Disk budget includes staging, final remux and publication copy (default 16 GiB,
configurable 1–64 GiB). Minimum free space is independently enforced (default
1 GiB); publication space is conservatively reserved. Budget/device/source/
renewal failures stop and retain verified recovery segments. Cleanup removes
only this writer's known filenames; unrelated user files are retained even in
the staging directory. No recursive user-directory cleanup occurs.

The Dataset's optional `gameplay_video_recordings` metadata stores relative media
and index paths, SHA-256 identities, source provenance, actual FPS and accounting.
The bounded JSON index stores PTS, original capture time, frame ID and publication
sequence. Video addresses are lazy offline frame records; no still frames are
pre-extracted or inserted into YOLO training. Replay checks media/index hashes at
open and file identity/size/mtime at each decode. Teaching commits and reads
revalidate durable media/index hashes through the Store. Hashes are integrity
links, not source signatures or proof of input/actions.

Frame-address ranges plus the exact sequence fingerprint/index hash bind GTW2
teaching to reproducible video PTS. The inspector shows PTS ranges and the
three-track graphic uses video time. File/source drift retires pixels or rejects
teaching. Human review remains human evidence; no verified action promotion.
Playback has one presentation clock in the existing widget, advances by actual
PTS and supports pause, seek and previous/next frame. Video time is never Live
SceneState freshness. Changing view/source or closing Gameplay retires decoding.

Recording diagnostics show duration, encoded frames, timestamp FPS, queue drops,
publication gaps, file bytes and renewal count. The status tooltip contains copy
time/bytes, bounded queue, shell-process CPU time, capture-owner counters,
SceneState count and existing device-health facts. Missing optional diagnostics
remain unavailable; the Capture Owner's health admission remains mandatory.

## Windows acceptance (USER-LIVE PENDING)

1. Start Koyori from this checkout using `start_koyori.bat`; load the updated
   Resident owner once (Home Restart Resident), then explicitly bind a window.
   Open Gameplay / Live and wait for its real authorized image.
2. Choose the save location, **最长 10 分钟**, quality and adequate total disk
   budget/free-space reserve; click **开始连续录像 · H.264**. Check the codec
   status. Keep playing for ten minutes; the UI should report renewals after
   60 seconds and continue beyond 120 seconds without changing the AI cadence.
3. Stop/save (or let the duration limit finish). Confirm Saved → Replay, actual
   frame count/PTS, play/pause, timeline drag and previous/next frame. Add and
   save one GTW2 teaching interval; close/reopen and confirm its source/time link.
4. Repeat a short recording with a second independent authorized window/size.
   A target switch during recording must stop and report interruption, without
   mixing sources or sending input. Explicit partial recovery must be labelled.

The default 30-minute and 60-minute limits are product authorization budgets,
not claimed measured performance. A synthetic NVENC probe, accelerated lease
tests or offscreen Qt success cannot graduate Windows gameplay recording.

Focused gate: `tools/run_vf2_authorized_video_recording_focused_keep_open.bat`.
No Full Regression, real input, IC/TBS changes or formal-branch integration.

## Validation recorded 2026-10-12

SOURCE / FOCUSED CANDIDATE; USER-LIVE PENDING.

- Unified focused gate: **1094 passed in 178.63s**, 98 test files.
- Changed-source compile: **15 files PASS**, PyAV 16.1.0.
- Architecture Guard: **0 errors / 0 warnings**; Git diff check PASS; BAT 4/4 PASS.
- Final VF2/VF1 targeted check: **85 passed in 21.77s**.
- Actual local NVENC codec probe: 1600×900 H.264, six timestamped frames,
  final MP4 decodable and random frame decode successful. This is a codec probe,
  not a real gameplay-duration or FPS measurement.

The deterministic gate covers real software H.264 encode/decode/remux, two
geometry/source families through recorded OS boundaries and the formal Resident
shared plane, authenticated same-scope renewal and fixed deadlines, cancellation
on both sides of the Dataset commit boundary, source/Runner/shutdown revocation,
health denial before the encoder probe, disk/codec failure, explicit partial
recovery, portable Store publication, Replay seek/playback and GTW2 teaching
save/reopen/content drift. Accelerated capture timestamps and lease clocks do not
prove ten minutes of wall-clock recording. No Full Regression or real input ran.
