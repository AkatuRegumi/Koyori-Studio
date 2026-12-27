# GTW3 — Gameplay teaching to canonical Blueprint candidate

Base: `af0a979824d5fb6d89c02edc0b79af42ee60baa0`.
Branch: `feature/gtw3-gameplay-teaching-blueprint-candidate`.
VF2 ten-minute Windows video acceptance remains USER-LIVE PENDING.

## Actual product chain

Existing Gameplay Replay / teaching inspector → explicit creation →
`AnnotationProjectStore.read_gameplay_teaching()` → exact Dataset revision/hash,
record revision/review, sequence fingerprint, source frame order, original
capture Frame ID/publication sequence and optional video PTS → explicit human
binding form → existing NodeSpec authoring query /
CapabilityCatalog / CompositionProposal / BlueprintDraftRecipe → existing
`materialize_blueprint_draft` → standard Validator / Compiler → RuntimePlan
preview → normal Blueprint v2 serializer → reopen and revalidate.

There is no alternate JSON interpreter, execution chain, candidate database,
Dataset Store, Capture Producer, Runner, learned-skill install or memory write.
The new adapter and form are authoring consumers. Candidate provenance lives in
the normal Blueprint's `meta.gameplay_teaching_blueprint_candidate`; it is an
integrity link, not a trusted signature or runtime/input authorization.

Human descriptions/suggestions are preserved verbatim as saved evidence, never
parsed into keys, detectors, coordinates or assumed timing. Unsaved teaching
blocks creation. Three explicitly selected records must be human reviewed and
retain observation → action → result start-frame order. Overlapping ranges
remain visible evidence, not a reconstructed input trace.

## First supported authoring shape and honest gaps

The existing bounded verified semantic ControllerTask supplies one dispatch,
fresh post-action observation and its existing causal/terminal contract. The
normal graph is: start → optional bounded wait → strictly fresh SceneState →
selected predicate → bounded verified semantic action. Failure/unknown,
condition false, cancellation and timeout route to the existing `core.fail`.
There is no blind input retry (`single_attempt`, one attempt). Waiting happens
before reacquisition, never by acting on a saved video frame.

The first form selects typed `presence_flag` or `scalar_measurement` outputs from
an actual resolved ObserverProfile and actions from an actual GameControlProfile.
It requires explicit timing, targetless-action consent and human binding review.
Recorder rectangles remain historical spatial evidence; they are not live
ActionTargets. Text/entity-only recognition, spatial actions, an absent semantic
action (including an unconfigured jump), or an unmodelled observation remain
visible gaps. The form does not manufacture a recognizer or infer Space from
“jump”. No model/provider is required for this manual authoring route.

Select a normal **resource-only Blueprint**: one `core.start`, formal resource
providers and no behavior edges, the existing environment-seed contract. It must
declare CaptureSource, CaptureTransport, ObserverProfile and GameControlProfile.
Use **在现有 Blueprint Studio 补充正式资源…** for the established typed resource
editor, then explicitly save/select that configuration. The adapter does not
adopt a previous Project implicitly. Input policies, transport compatibility and
live WindowTarget admission remain existing runtime obligations for GTW4.

Missing bindings can be saved as an ordinary Blueprint candidate with an
explicit fail-stop graph and exact unresolved choices. This is labelled
BINDINGS_MISSING, never COMPILE_OK merely because a fail node can compile.
The real materializer's rejected structure/ParamSpec diagnostics are shown as
COMPILE_FAILED and must be corrected before that structure is saved. A complete
candidate labelled COMPILE_OK has actually passed the standard compile chain;
its live verification remains PENDING, never VERIFIED_SKILL.

Saved candidates support reopening, editing the binding form, regeneration and
resaving. Edited fields revoke the UI's old compile result immediately. Source,
record, media/index, resource Blueprint or declared model-dependency hash drift
revokes qualification on compile/save/reopen; reselect/recreate explicitly.
Existing dependency-closure verification is reused; no model bytes are copied.
Relative model dependencies require saving next to the resource Blueprint or
first packaging resources through the established tools. Save uses a temporary
normal serializer output, exact existing-file checks and atomic replacement;
an external editor conflict or disk error does not overwrite user files.

## Windows check (USER-LOCAL UI PENDING; no actual input required)

1. Start this checkout. Open Gameplay → Replay and explicitly select the saved
   DNF recording. In **攻略教学**, save and human-review one trigger, action and
   result record. No need to record again for GTW3.
2. Click **根据这段教学创建技能候选**. Expand the evidence tree: check record
   revisions, source frames, PTS (videos), suggestions and spatial limitations.
3. Select the formal resource Blueprint; choose each saved teaching record,
   available trigger/result output and an explicitly configured semantic action.
   Choose timing and confirm the targetless action and binding correspondence.
   If a required recognizer/action is absent, confirm the honest gap; do not
   substitute an unrelated control just to make the candidate compile.
4. Click **审核并生成／重新编译候选**, then explicitly choose a save location.
   Open the saved normal Blueprint in the existing Studio if desired. Reopen
   from the teaching panel, edit, regenerate and save again.
5. Change a teaching revision or resource configuration; old qualification must
   become STALE. Restore/reselect with human review; no action should execute.
   Repeat with a second independent recording/layout/control family.

Gate: `tools/run_gtw3_gameplay_teaching_blueprint_candidate_focused_keep_open.bat`.
No Full Regression, real input, IC/TBS changes or formal-feature integration.
GTW4 execution, causal verification and formal admission are outside GTW3.

## Actual focused validation (2026-10-12)

Final unified gate: **1178 passed in 276.34s**, 104 unique test files;
changed-source compile **6 files PASS**; Architecture Guard **0 errors /
0 warnings**; Git diff check PASS; BAT **4/4 PASS**, exit 0.
GTW3-only regression: **45 passed in 27.23s**. Two independent discrete
recording/resource/control families and two encoded video geometries exercise
the real Store, normal materializer, Validator/Compiler, serializer and Qt form.
Video cases check actual indexed PTS, original capture IDs and publication
sequences. Hash/revision drift, missing/unreviewed/out-of-order bindings,
invalid ParamSpecs, disk failure, existing-file conflicts and execution-owner
negatives are covered. Fixture helpers are Git-tracked; recording/media/model
dependency fixtures are deterministic temporary test resources, not user assets
or claims of a trained recognizer or real Windows capture.

Status: **GTW3 SOURCE / FOCUSED CANDIDATE; USER-LOCAL UI PENDING**.
No real input, Full Regression or Windows video acceptance was run in GTW3.
COMPILE_OK remains a compiler result, never verified skill/admission truth.
