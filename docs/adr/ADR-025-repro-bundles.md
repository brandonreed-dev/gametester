# ADR-025 — A repro bundle is a manifest, and "missing" is a status

**Status:** Accepted · 2026-11-19

## Context

FR-9.8 asks for a bundle per defect — action trace, video, logcat, Perfetto trace, telemetry slice,
AVD snapshot, device/build metadata — whose acceptance is *"bundle replays to the same failure"*. No
device exists in this environment, so three of those artifacts cannot be produced. The temptation is to
write the files that do exist and call it a bundle; a reader would then see a directory that looks
complete and has no video, and "replays to the same failure" would quietly mean "contains some files".

## Decision

**1. The manifest is the artifact.** `manifest.json` lists **every** artifact with `status`
(`present` / `missing`), `detail`, `path`, `size_bytes` and `required`, plus the replay block (run id,
window, actions) and the metadata (build, device, model set, defect). A bundle is judged by its
manifest, not by what a directory listing happens to show.

**2. "Missing" carries a reason.** The three device-only artifacts are always listed:
`video.mp4` — "screen recording requires a device"; `perfetto.trace` — "a Perfetto trace requires a
device"; `snapshot.avd` — "an AVD snapshot requires a running emulator". A text artifact with nothing
recorded says what was looked for ("timestamps of keyframes in the window: nothing recorded").

**3. `complete` is the only honest answer to "can this be replayed?"** It is true only when every
required artifact is present. `provided=` marks a device artifact present with its real size when a
run supplies one, so the same code path produces a complete bundle on a machine with an emulator and
an incomplete one here.

**4. The slices come from the replay window.** Telemetry events are filtered to
`[from_ms, to_ms]` and sorted by `(t_ms, kind)`; logcat prefers the defect's own excerpt, which the
detector now captures as the whole crash block (up to eight lines per occurrence) rather than the
`FATAL EXCEPTION` header alone — the header says a crash happened, the block says where.

**5. Keyframes use first/last seen, not the repro window.** The repro window ends at the first
occurrence; a visual defect present at 12.0 s, 12.2 s and 12.4 s must list all three frames, or the
bundle under-reports how long the fault lasted. (This was a bug: the window's end truncated the list
to one frame.)

**6. One bundle per build defect.** UX findings get none (ADR-023 §6): they are not defects, and a
bundle implies "replay this to see the bug".

**7. The CLI reports the state and gates optionally.** `repro-bundle` exits 0 when every artifact is
listed with a reason, and `--require-complete` fails unless everything is present — a CI gate that can
be switched on the day a device exists, without changing the format.

## Evidence

```
$ testerd repro-bundle --out out/repro --build demo-42 --device emu-5554
9 bundle(s) under out\repro
  fab7fa715a87: 4/8 artifacts · missing: frames/manifest.json, video.mp4, perfetto.trace, snapshot.avd
    out\repro\crash\crash-run-fab7fa715a87
    incomplete: the missing artifacts need a device
  …

$ testerd repro-bundle --out out/repro --require-complete
exit 1        ← the honest answer without an emulator
```

The crash bundle's `logcat.txt` holds the exception and the `MainActivity.onResume` frame;
`telemetry.jsonl` holds the states, inputs and progress inside the replay window; `actions.json` holds
the taps the repro block names.

## Consequences

Positive: the format is reviewable and testable today; a reader can never mistake a partial bundle for
a replayable one; the device work becomes "fill these three slots" instead of "design a bundle"; a
retention policy can size bundles from the manifest before copying anything.

Negative: **no bundle in this repository is replayable**, and that is visible in every summary line
(4/8). The manifest also names artifacts that will need a producer each — video capture, Perfetto
collection, snapshot export — none of which exist yet. And `provided=` only records their presence; it
does not verify that the video matches the run, so the metadata's run id is the only link between them.

## Alternatives rejected

| Option | Why not |
|---|---|
| Write only the artifacts that exist | a partial bundle that looks whole; the reader cannot tell |
| Omit device artifacts until a device exists | the format would be invented later, under time pressure |
| One bundle per run | triage needs one directory per defect, not one per run |
| Copy the whole run directory per defect | duplication, disk, and no statement about what matters |
| Fail the CLI when incomplete | makes the tool unusable in this environment; `--require-complete` is opt-in |

## Verification

* `tests/test_repro.py` (11): artifact statuses and device reasons, `write()` layout and manifest
  contents, the crash excerpt, windowed and sorted telemetry, keyframes across occurrences, provided
  artifacts marking a bundle present with a size, metadata round-trip, one bundle per defect (none for
  UX or clean runs), summary contents, determinism, CLI exit codes with and without
  `--require-complete`.
* `testerd repro-bundle`: 9 bundles written, exit 0; `--require-complete` exit 1.
