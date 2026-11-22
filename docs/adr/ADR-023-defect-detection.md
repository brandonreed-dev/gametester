# ADR-023 — A defect is a claim with a signature and a witness

**Status:** Accepted · 2026-11-19

## Context

FR-9.4…FR-9.9 and SM-6: a crash and a softlock planted in a build must be **found**, repeats of the
same crash must **group**, a clean run must stay clean, and a human-mode failure must not be filed as a
build defect (FR-7.5). Detection therefore has two failure modes to avoid: missing the planted bug, and
inventing defects that waste a developer's afternoon.

## Decision

**1. Normalise before grouping.** A signature is the part of a failure that survives a new PID, a new
address and a new build: `crash:<exception class>:<top app frame>`, `anr:<package>:<normalised
reason>`, `native:<signal>:<library>`. Line numbers, addresses, hex ids, PIDs and counts are replaced
with digit-free placeholders — the first version wrote `0x?`, which the number pass then rewrote to
`Nx?`; placeholders must not match the rules that follow them.

**2. The frame that matters is ours.** A stack whose top frames are `android.os.Handler` says nothing
about which bug this is; the scanner prefers the first frame inside the crashing package, then the
first non-framework frame, then whatever exists.

**3. `defect_id = sha1(signature)[:12]`.** Stable across runs and processes. Python's `hash()` is
randomised per process, which would have made "first seen 3 runs ago" impossible — the first draft used
it and the determinism test is what would have caught it.

**4. Four rules over one immutable snapshot.** `BugDetector.detect(RunEvidence)` returns crashes/ANRs
(logcat), `block` (a frozen state window), `perf` (p95 ratio and memory growth) and `visual` (oracle
flags grouped by kind). Snapshots mean a recorded run can be re-analysed with new thresholds without
re-running the game.

**5. A softlock must be acted in.** A window counts only if input was delivered *and* goal progress
did not move. Idling at a menu is not a bug; a slow scene with a moving progress bar is not a bug. Both
have tests that assert the detector stays silent.

**6. Human mode files UX findings, not defects.** The same stall becomes `cls="ux"`, `severity=minor`,
`is_defect=False`; `clean` means *no build defects*, so a human session that ends in a stuck screen
does not fail the build but still appears in the report.

**7. Not measuring is not passing.** A perf comparison with fewer than 30 samples per side produces a
note (`perf not evaluated: 10 run / 120 baseline samples, 30 needed`) rather than silence — the same
three-state discipline as the oracles (ADR-011). A run with no frame times at all produces no note,
because perf was never part of it.

**8. Triage is part of the record.** Every defect carries class, severity, confidence, owner hint,
evidence and a repro window (the actions before the failure). The report sorts blockers first.

**9. Intake is one adapter, not a second model.** `defects/intake.py` maps what the run loop already
has onto `RunEvidence`: `RunData.state_timeline` → states, the action trace → inputs (accepting
`t_ms` or `at_ms`, dropping untimed entries that cannot anchor a window), failed visual `CheckResult`s
→ flags tagged `golden_drift`, and the `frame_time_ms`/`memory_mb` metrics → perf series when no
explicit list was passed. The recorder's log lines now carry an optional timestamp, and intake keeps
them only when **every** line has one: a partial alignment would place a crash next to the wrong
action, which is worse than no timestamp at all.

## The fixture

| Run | Planted | Result |
|---|---|---|
| `crash` | one NPE twice, different PIDs and line numbers | 1 blocker, `x2`, one id |
| `anr` | the same ANR twice | 1 blocker, signature `anr:com.studio.game:…` |
| `softlock` | 15 s frozen, 7 taps, progress flat | 1 blocker (`block`, medium) |
| `human` | the same stall, human mode | clean; 1 UX finding |
| `perf` | p95 27.9 ms vs 17.8 ms (+56 %) | 1 major (`perf`, high) |
| `visual` | 3 black frames | 1 major, `x3` |
| `recorded` | the softlock again, through `RunRecorder` + `StateGraph` + intake | 1 blocker, 15.0 s window |
| `recorded-visual` | a crash with log times + a failed golden check | 1 blocker + 1 `golden_drift` |
| `clean` | nothing | clean, no defects, no notes |

SM-6: **2/2** planted bugs detected, and the clean run proves the rules can stay quiet.

## Consequences

Positive: repeats group into one defect with an occurrence count; the same bug keeps one id across
runs; every positive rule has a negative test; the repro window makes a report actionable without the
video.

Negative: logcat is heuristic — engines with custom crash handlers or non-Android targets will need
their own scanners. The perf rule compares a point estimate of p95 with a sample floor and ratio
tiers, not a confidence interval, so it can be noisy on short runs by design. And the repro is a
window plus evidence references, **not yet a bundle on disk**: FR-9.8 wants video, Perfetto, a
telemetry slice and an AVD snapshot, none of which exist without a device.

## Alternatives rejected

| Option | Why not |
|---|---|
| Hash the whole stack trace | one extra frame splits a repeated crash into two defects |
| Group by exception message | `level 3` and `level 7` merge distinct bugs |
| Any frozen screen is a softlock | menus and pause screens would dominate the report |
| Human-mode stalls as defects | triage noise; FR-7.5 asks for findings |
| Flag on p50 | the tail is what players feel; p50 hides it |
| Flag perf from the first sample | one slow frame is not a regression |

## Verification

* `tests/test_defects.py` (29): signature grouping across PIDs/line numbers/addresses, ANR reason
  normalisation, native signals, app-frame preference, `normalise` placeholders, percentile maths,
  crash severity and repro, softlock positive/negative/progress, human-mode UX, perf flagged/not
  flagged/insufficient samples, memory growth, visual grouping, report ordering, deterministic
  scenario, CLI exit code, and the intake path (metric fallback, explicit overrides, untimed actions,
  aligned log times, a recorded crash with a timestamp, a recorded softlock).
* `testerd sim-defects`: 9 runs, SM-6 2/2, exit 0.
