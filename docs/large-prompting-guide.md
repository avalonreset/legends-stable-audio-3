# Hosted Large: full songs first

For full songs and continuous music sets, request **380 seconds per song**.
The Legends CLI sends this duration explicitly. The upstream API's omitted-field
default remains 190 seconds. Set `--duration` deliberately for short cues,
loops, SFX, or an explicit user override.

Live Platform pricing and empirical canary verification on 2026-12-03 confirmed
8 credits ($0.08) per successful Stable Audio 3 generation regardless of
duration (down from earlier 26-credit v2beta references; `production-plan` keeps
the conservative 26-credit ceiling by default and supports `--credits-per-job 8`).
Optimize usable music per paid job. Short trials do not save credits under
flat-rate pricing. Verify current pricing before execution; the planner's cost
is a reference estimate.

## Calibrate the arrangement at production length

1. Extract the musical role, desired character and arrangement from the brief.
   "For a video" does not imply sparse music, shortened songs or a hard runtime.
2. Generate one full-length 380-second candidate with 8 steps, CFG 1 and WAV
   output. Describe development, a breakdown, a varied return and an ending.
3. Check the whole recording for rhythm continuity, genre drift, repetition,
   musical development, ending quality, unwanted vocals and artifacts.
   Separate listening observations from signal measurements. Record absent
   listening review as unreviewed, never as a creative-quality pass.
4. Expand a successful direction into a small set of full-length variations.
   Reuse accepted calibration recordings as production sources. Preserve all
   originals and generation IDs; recover submitted jobs instead of paying twice.
5. If a long candidate fails, revise the prompt or seed before automatically
   shortening everything. A shorter comparison is justified by documented
   quality problems or an explicit brief. For comparisons, hold other settings
   fixed and compare multiple requested seeds if results are uncertain.

Discovery files are a separate role. They cannot silently fill a production
set. The arrangement validator requires a promotion reason for discoveries.
Longer is a value-oriented starting policy, not a guarantee of better music.

The official technical report evaluates Large at 20, 120, 190 and 380 seconds.
Aggregate prompt alignment falls at 380 seconds, with reported ambient/classical
bias. This is a risk to evaluate. It does not establish preferred D&B song
lengths or justify treating all dense genres as two-minute songs. Local GPU
memory recommendations do not constrain hosted Large.

## Plan songs independently of the final runtime

```sh
legends-sa3 production-plan --minutes 20
```

This plans four 380-second songs. The printed 12-second overlap is only a
count estimate. The actual set duration follows the chosen sources and
individual musical transitions; there is no automatic trim to 20 minutes.

Approximate is the default. `--runtime-intent minimum` plans sufficient sources.
`--runtime-intent exact` explicitly records the need for a separate final edit;
it does not secretly crop the arrangement. A genuinely exact deliverable must
be edited and verified as a separate requested output.

## Choose transitions from the recordings

Use [the arrangement workflow](arrangement.md) to record separate cue times,
overlap lengths, curves and reasons for each pair. Keep complete arrangements
by default. Trim only for a stated musical or explicit editorial reason.
Beat estimates alone are not phrase detection. Energy thresholds alone cannot
distinguish a slow introduction from unwanted silence.

There is no universal crossfade duration. Preserve the first opening and final
ending. Master the assembled float WAV, check peaks and loudness, and export
lossless and listening formats. Preserve raw and standalone tracks separately.

## Prompt shape

```text
TrackType: Music, VocalType: Instrumental, Genre: [genre], [BPM] BPM,
[instruments], [groove], [mood], full-length extended instrumental composition.
[Developed introduction, sustained groove, evolving themes, breakdown,
varied return, and musical ending]. [Production character].
```

This is descriptive conditioning, not a guarantee of timed sections.
Large has no exposed negative-prompt field.

## Sources checked 2026-12-03

- https://platform.stability.ai/docs/api-reference
- https://platform.stability.ai/pricing
- https://arxiv.org/html/2605.17991
- https://stability.ai/guides/stable-audio-3-prompt-guide
