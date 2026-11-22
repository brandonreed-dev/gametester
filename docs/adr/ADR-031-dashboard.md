# ADR-031 — One page from the artefacts, not a service

**Status:** Accepted · 2026-11-19

## Context

FR-10.1 asks for an HTML report per run that opens offline with no external assets; FR-10.4 asks for a
live dashboard under 500 ms lag, which needs a device and a socket the harness does not have here. The
artefacts a report needs, however, all exist on disk: grounding records, OCR records, text-JSON records,
swap measurements, a defect report and the slot resolution. A second implementation of those numbers
inside a web app would drift from the first one within a week.

## Decision

**1. Read, never recompute.** `dashboard.collect()` loads the JSON files the runs already wrote. Every
number on the page is the number in a record; the footer lists the directories it read and how many
records each held, so any figure can be traced to a file.

**2. One file, no assets.** Inline CSS, no JavaScript, no fonts, no images. The page is a snapshot that
can be emailed, committed or opened on a machine with no network — and it renders identically because
there is nothing to fetch.

**3. Escape everything.** Model names come from filenames, and a filename can contain `<script>`. A test
runs a hostile name through the renderer and asserts the tag is escaped while the page still renders.

**4. Sections that say "no data".** Missing directories are not an error: the OCR table prints
`no data` when no OCR run exists. A dashboard that crashes on a fresh checkout is worse than one that
admits it has nothing.

**5. Bars are honest about direction.** Accuracy and recall bars fill to the right; latency is a number,
not a bar, because a shorter bar would look "better" without a scale. Swaps carry `within 5s` /
`over 5s` against SM-7 rather than an unbounded bar.

**6. The slots section is optional input.** `--models` resolves slots at render time; without it the
page shows the measurements and leaves the slot table empty. Resolution is the same code the `slots`
command uses, not a copy.

**7. The stick section is the one interactive part, and it stays offline.** `--sticks` takes a
`sim-sticks` report: the paused frame is inlined as a 420 px JPEG (not the 1.3 MB PNG — the overlay
only needs to locate regions) and the proposals are drawn on it as an SVG in the frame's own
coordinate space, so circles line up at any page width. Regions accepted by echo are solid green;
ones the echo never confirmed are dashed red. Each region has a checkbox, and a twelve-line inline
script keeps a `confirm((...))` line in sync — the exact call from ADR-033, produced by clicks instead
of hand-editing indices. The page still writes nothing and fetches nothing.

## The page, from the real artefacts

```
dashboard: 24 grounding · 5 OCR · 28 text · 7 embeddings · 3 systemone · 2 novelty · 2 swap · 10 defect row(s) · 10 slot(s) · 3 stick proposal(s)
saved: out\dashboard.html   (42 KB, 3.4 KB of it the frame preview)
```

It shows `Qwen3.8-4B` at 77.8 % hit with a 4.55 s worst swap, `MiniCPM-OCR` at 100 % exact, the text
bench's valid/actionable/correct columns, `embeddinggemma-2-Q8_0` at 94.4 % top-1 retrieval, six
resolved slots plus the embedder and two `unresolved` reflex slots with their
first two refusal reasons each, the defect cards from `sim-defects` — blockers first, UX findings
included — and the two real sticks with the decorative ring that vision proposed and echo rejected.

## Consequences

Positive: the whole system is legible in one file, generated in milliseconds, with no server and no
build step. The numbers cannot drift from the harness because they are the harness's outputs.

Negative: **it is a snapshot, not a live view.** There is no timeline scrubber (FR-10.2 needs recorded
frames and actions), no device mirror and no pause/kill (FR-10.4), and no trend across runs beyond what
the tables show. The page also grows linearly with the number of records; a hundred runs would need
filters or aggregation that do not exist yet.

## Alternatives rejected

| Option | Why not |
|---|---|
| A JS charting library | an external asset, and FR-10.1 says offline with none |
| A web service with a websocket | requires the device and a deployment; FR-10.4 is a later phase |
| Recompute metrics in the dashboard | a second source of truth that drifts from the bench |
| One page per run only | the cross-run view is what makes six bundles comparable |
| Omit unresolved slots | hides the honest gaps the resolver exists to surface |

## Verification

* `tests/test_dashboard.py` (8): every section present with a hostile model name escaped, missing
  directories rendering `no data`, swap median/worst from generations, defect ordering with UX findings,
  an absent defect report, the file writer, sources traceability, and the CLI.
* `testerd dashboard --models <folder>` over the real artefacts: 42 KB page, ten sections, 10 slots,
  3 stick proposals, 1 embeddings measurement.

## Update (2026-11-20)

The live view and scrubber this ADR deferred now exist as `testerd live` over adb (ADR-041): a local
HTTP page polling 480 px JPEGs from a 48-frame ring, with click-to-tap. That is a separate surface from
this page, which stays a snapshot with no server. On BlueStacks it measures 4.0–4.3 fps; the emulator
gRPC path would be the fast one, and it is still the path P0 requires.
