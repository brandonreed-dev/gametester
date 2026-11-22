# GameTester

A local-first Android game testing harness that plays your builds like a human, on a device that
looks like a real phone, and reports defects with reproducible evidence.

> **Status: P0 complete; P1 core complete; P2 core complete.** The device bridge works and is
> tested. **Three engine SDKs** are implemented — Unity (`UPM`), Unreal (`uplugin`) and a header-only
> custom-engine SDK — and **all three wire formats validate against the same protocol schema**. The
> C++ core is single-sourced in `packages/telemetry-core-cpp/` with drift detection, and the custom
> SDK is exercised end to end over real UDP/TCP loopback. Perception (motion detection, alpha-beta
> tracking, fingerprints, persistent state graph, temporal pyramid, contact sheets, offline analysis)
> and the conformance suite (ingest, ten checks, live runner, known-signal scenes) are in place.
> **The reflex tier is complete**: motion fitting, latency-compensated intercept solving, deadline
> scheduling, an urgency gate that aborts the tick, a recency-first onset walk, three control
> schemes (`tap_only`, `dual_stick`, `swipe_lanes`), a safety gate (forbidden regions, expectations,
> panic stop), a latency model with a 60 s expiry, and a scheme calibrator that fits dead zone,
> response curve and minimum hold in under 10 s. Four headless gates prove it: `sim-reflex` hits
> **100 % of moving targets at 30 fps** (45–90 ms latency), `sim-policy` **interrupts every
> projectile on its spawn frame** with zero stuck pointers, `sim-safety` **cannot confirm a
> purchase** without an explicit single-use expectation while a crash loop trips a panic stop that
> recovers cleanly, and `sim-calibrate` recovers all three stick parameters **within 9 %** with
> measurement noise (721 Python tests). **P3 has started**: grounding contracts are data, the
> coordinate convention is probed per model, and the semantic tier parses strictly (out-of-range
> means abstain), repairs once, gates on confidence and forbidden targets, and runs latest-wins off
> the reflex thread — `sim-grounding` proves an inverted contract **dispatches nothing**. The planner
> is in too: a goal tree with data-driven verification, a retry → backtrack → abort ladder and a run
> DSL that fails fast with the offending key — `sim-goals` completes the tutorial and level 1
> unattended, and `--softlock` proves the ladder ends in a repro. The DSL's checks now execute as
> oracles with **three-valued verdicts** (pass / fail / inconclusive) and evidence per check —
> missing data can never certify a run. Coverage is run-scoped too: node and transition coverage,
> orphans, stranded nodes and dead ends against the persisted map, which exposed a fabricated edge at
> every session boundary. The model adapter is in: contract-driven prompts, PNG frames, an
> OpenAI-compatible endpoint over `urllib` (no new dependency), typed errors — transport failures are
> terminal, malformed output spends the repair retry — and an in-process stub so the whole path is
> tested over real HTTP. The handbook is chunked by heading path and retrieved with BM25 —
> deterministic, explainable, and every hit cites its section (`handbook "how many enemies are in
> level 1"` → *Objectives*). The bench replays a **recorded-episode corpus** — the constant every
> bundle is scored against — with all-item denominators, four outcomes per item (hit / miss /
> refused / error), p50/p95 latency, a leaderboard and a Pareto front. Model discovery reads **GGUF
> headers only** — 22 bundles from a 69 GB folder, pairing projectors and draft heads, excluding
> generators, and naming the one orphan projector the registry notes had flagged. Capability probes
> follow: a nine-point marker grid measures grounding accuracy, infers the coordinate convention
> instead of assuming it, and counts refusals as misses. Coverage now drives exploration too: a
> frontier policy walks to the nearest unvisited screen (three moves from three seen screens to the
> whole reachable map) and reports stranded screens instead of chasing them. Model slots hot-swap as a
> transaction: quiesce, load, warmup, then the swap — a bundle that never warms up rolls back to the
> model that was serving. The llama-server adapter spawns, health-gates and stops one process per slot,
> and a process that exits fails the swap before any 200 on its port is believed. Decisions asked
> during a swap are tickets, not calls: parked FIFO, replayed on the generation that actually serves
> them, with `dropped: 0` reported and any backlog printed. The tier reaches that queue through one
> adapter, so a swap during a decision parks it and a dead slot makes the tier abstain instead of
> dispatching. Defect detection
> groups a crash by signature (new PIDs, addresses and line numbers do not split it), finds a softlock
> only when input was delivered into a frozen screen with no progress, and files human-mode stalls as
> UX findings — and it reads recorded runs through one intake adapter, so the run loop supplies the
> evidence it already collects. The planted crash and softlock are both found, and the clean run stays
> clean. Each defect gets a repro-bundle manifest: the action trace, log slice, telemetry and keyframes
> it has, and the video, Perfetto trace and snapshot it still owes — listed as missing with a reason,
> so a partial bundle can never pass for a replayable one. **The model loop is measured now**: with
> `llama-server` b12556 on an RTX 4070 laptop, three real swaps took 0.62 / 1.61 / 0.91 s (SM-7 pass,
> worst 1.61 s of 5), and the first real probe of the only bundle with a projector read grounding
> 66.7 % (weak, `top_left`) and — after the prompt contract stopped quoting its enum — JSON 100 %
> actionable. The same command on a 9 B bundle took 17.47 s and **failed** SM-7, which is why the
> budget has to be per-role and per-bundle rather than one number for every model. Six vision-capable
> bundles have now been scored on one corpus — P3's bench criterion — and the ranking is not what model
> size suggests: `Qwen3.8-4B` with the 4 B-class projector leads at **77.8 % hit / p95 12.3 s**, ahead
> of three 9 B-class bundles at 33–58 s (Qwythos and `qwen3_8_9B` 55.6 %, Ornith 33.3 %), with LFM3 at
> 22.2 % / 2.6 s and `Qwen3.5-2B` at 22.2 % but only 33 % valid JSON. A projector is bound to its
> model's `n_embd`, not its family: the 9 B projector loads with `qwen3_8_9B` and the 4 B one refuses
> it (`4096 vs 2560`). Three text bundles and a Q2_0 bundle cannot answer images (all marked
> `unsupported`, none ranked), and the two 3.5-family base files will not load in this llama.cpp build
> (`rope.dimension_sections`). The next batch of small VLMs did not change the ranking: LFM3-VL and
> Qwen 0.8B return one in-contract answer in nine, MiniCPM-V answers in pixels with no confidence
> (refused — clamping `x=500` on a 480 px frame would tap a corner), and Granite-Vision is a big-endian
> GGUF that llama.cpp refuses (the header reader now detects both endiannesses and `runtime-plan` warns).
> OCR got its own bench: `MiniCPM-OCR-1.0` read all twelve HUD lines exactly (100 %, CER 0.000,
> 7 s per crop), while `surya-2` returns layout JSON with bounding boxes instead of text — a layout
> detector in this build, recorded as such rather than as "0 % accurate". SM-7 now has production
> numbers: the 4 B vision pair swaps in 6.4 s cold and 4.1–4.7 s warm (planner-tier), the OCR pair in
> 0.7–1.9 s once cached (semantic-tier), while a 9 B bundle takes 17.5 s and fails outright. The
> text-only bench closed the last resolution gap: `Qwen2.5-0.5B` answers all six router/planner-style
> JSON tasks actionably in **83 ms** p50 but gets only **3 of the 4** tasks with an agreed answer right,
> `Granite4.2-8B` is 100 % correct in 1.10 s, and `qwen2.5-coder-1.5b` is 4/4 at 368 ms. LFM3-1.7B is
> also 4/4 at **389 ms** once `--reasoning-budget 0` is passed — its earlier "empty responses" were
> `reasoning_content`, not a template fault (ADR-030 correction).
> Eight of ten slots now resolve — semantic → `Qwen3.8-4B`, OCR → `MiniCPM-OCR`, fallback →
> `LFM3-Omni-2B`, router → `Qwen2.5-0.5B`, planner → `Granite4.2-8B`, judge → `Qwen3.8-4B`, embedder →
> `nomic-embed-text-v1.5` (100 % top-1 retrieval, min margin +0.009, 768-dim, p95 25 ms; found in
> Ollama's blob store and hardlinked in), `bge-small-en-v1.5` second (also 100 % at p50 2.7 ms,
> 384-dim, from a WordPiece tokenizer we had to supply) and `embeddinggemma-2-Q8_0` third at 94.4 %;
> the reflex slots now
> have **measured** candidates — `Yolo26n` and `Yolo-v10n` load but cost 21/25 ms p95 on CPU against a
> 10 ms budget, so they are refused on the number rather than on absence (ADR-035). All of it is on one
> offline page: `testerd dashboard` renders 24 grounding runs, 5 OCR runs, 28 text runs, 7 embeddings
> runs, 3 decision-model runs, 2 novelty runs, 2 swap records, 10 defect rows, the 10 slot decisions and 3 stick
> proposals — drawn on their paused frame with a checkbox per region — into a 42 KB HTML file with no
> external assets. **P4 has
> started**: personas are validated data — log-normal reaction with Hick scaling and fatigue drift,
> Fitts movement, Bézier paths with jitter and overshoot — and the APM ceiling is enforced in the
> scheduler, not the policy. `sim-persona` measures 600 taps 0.6 % off the declared sigma, 0.8 % off
> the reaction median and 0.6 % off a calibration round-trip, refusing 60 of 300 actions above the
> ceiling. The other three schemes are in: `drag_merge` (one pointer, 12-sample Bézier, persona jitter),
> `rhythm_multitouch` (a finger per lane, no collisions on simultaneous notes) and `tilt_steer` (EMA
> smoothing, noise, deadzone), all dispatched by name — `sim-persona` reports `drag 12 moves · rhythm
> 3 finger(s) · tilt max step 12.05 deg`. Stick detection (FR-13.7) is in too: gradient-Hough circles
> propose, a touch-echo pass rejects decorative rings, and nothing becomes input configuration until it
> is confirmed — `sim-sticks` finds both 190 px sticks within 0.7 px and rejects the decoy in 88 ms.
> `bench-sticks` then measures twelve rungs — including the same rings over a UI-corpus HUD (counters, a
> bright button under the right ring, two minimap rings), which lands both sticks at 1.1 px and rejects
> the minimap — plus translucent, faded, ticked, thumb-occluded, blurred, two-decoy, three boundary rows
> and one unsupported, and reports a **contrast floor of level 62 on a ~31
> background** instead of a caveat — below it the ring is simply invisible. Grounding and OCR moved off
> the black-square baseline: `testerd ui-corpus` renders 15 labelled screens with real text, buttons, a
> minimap decoy and thumb occlusion (ADR-038), and on it `Qwen3.8-4B` scores 60 % centre / 93 % inside
> the control while `MiniCPM-OCR` reads all 30 crops at **100 % exact, CER 0.000**; the sub-2B VLMs fail
> the JSON contract entirely, and two 9 B models are slower and less accurate than the 4 B. `sim-novelty`
> gives the embedder slot its first consumer and a measured threshold (nomic 0.70, bge 0.80), and
> `models/launch.yaml` carries the flags Julia and LFM3 need (ADR-039/040). A second model batch
> (ADR-042) measured eleven files and refused most of them by name: the **int8 YOLOv10n does not run at
> all** — ORT's CPU EP has no `ConvInteger` kernel — so reflex is still refused on operator support; RF-DETR
> had been failing on the probe's own 224 feed and runs at 289 ms once fed 640; `granite-4.2-3b` is 100 %
> once its reasoning budget is off (16.7 % without); KORMo grounds **0/15** because it writes
> `{"x":500, 470}`, a missing `"y"`; and `paraphrase-mpnet-base-v2` enters the embedder order third at
> **97.2 % / 5.7 ms**. Last open item, the live
> dashboard (FR-10.4), now exists for targets that speak adb rather than emulator gRPC: BlueStacks on
> `127.0.0.1:6610` passes `adb-doctor` at **3.73 fps** with a tap that changes the screen in **2.1 s**,
> and `testerd live` serves that feed with a scrubber and click-to-tap at **~4 fps** (ADR-041). P0's
> 55 fps gate is still unmet — that needs an AVD started with `-grpc`, not an adb emulator. Still open:
> real game screenshots (the corpus is synthetic), P1's live conformance, P2's device acceptance and a
> real recording for calibration, reflex exports under 10 ms, and 55 fps capture on a device we can
> start with gRPC.

## Design in one screen

```
                      ┌─────────────── ORCHESTRATOR ───────────────┐
                      │ goals · coverage · oracles · bug detector  │
                      └───────┬───────────────────────────┬────────┘
    decision + actuation      │                           │   supervision (debug builds only)
    ┌─────────────────────────▼──────────┐   ┌────────────▼─────────────────┐
    │ perception → policy → motor        │   │ telemetry bridge → ingest    │
    │ (always on, works on release APK)  │   │ (ground truth, input echo)   │
    └─────────────────────────┬──────────┘   └────────────┬─────────────────┘
                              │                           │
                              └────────► ClockModel ◄─────┘
                                          │
                         ┌────────────────▼─────────────────┐
                         │ ExecutionTarget (AVD / physical) │
                         └──────────────────────────────────┘
```

Three cognitive tiers, because a 2–4 B vision model needs 150–500 ms and a frame is 33 ms:

| Tier | Cadence | Budget | Job |
|---|---|---|---|
| Reflex | every frame | < 10 ms | detect targets, track motion, interrupt-if-urgent |
| Semantic | 1–5 Hz | 150–500 ms | ground language to elements, read HUD, "what changed" |
| Planner | 0.2–1 Hz | seconds, async | decompose goals, analyse failures, write reports |

## Repository layout

```
docs/SPEC.md                     the specification (authoritative)
docs/adr/                        thirty-two architecture decisions
packages/telemetry-protocol/     wire protocol v1 + JSON schema + conformance checklist
packages/proto/                  vendored emulator_controller.proto (unmodified upstream)
engines/unity/                    Unity telemetry package (UPM) + .NET validation harness
engines/unreal/                   Unreal telemetry plugin (.uplugin) + C++ core validation
engines/custom/                   header-only C++17 SDK + loopback validation harness
packages/telemetry-core-cpp/      canonical C++ core (copied into both C++ SDKs, drift-checked)
services/testerd/                daemon: gRPC client, capture, clock, input, doctor
services/testerd/perception/     detector, tracker, fingerprints, state graph, temporal pyramid
services/testerd/motor/          motion models, intercept solver, gesture scheduler, reflex loop
services/testerd/persona/        human-likeness: distributions, paths, guardrails, calibration
services/testerd/cognition/       grounding contracts, coordinate probe, semantic tier, queued model
services/testerd/planner/         goal tree, verification, recovery ladder, run DSL
services/testerd/oracles/         run recorder, the four DSL checks, verdict
services/testerd/coverage/        run-scoped coverage, report, frontier explorer
services/testerd/runtime/         model slot: swap transaction, llama-server adapter, decision queue
services/testerd/defects/         logcat signatures, four detectors, intake, triage, repro bundles
services/testerd/dashboard.py     one offline HTML page from the run artefacts
services/testerd/handbook/        handbook chunking, BM25 retrieval, citations
services/testerd/bench/           corpus, scoring, leaderboard, Pareto front, OCR bench
services/testerd/registry/        GGUF headers, bundle pairing, registry.yaml loader
services/testerd/probes/          synthetic marker frames, grounding and JSON probes
services/testerd/telemetry/      protocol v1 ingest: UDP state, TCP reliable
services/testerd/conformance/    executable checks + live runner
services/testerd/proto/          generated gRPC stubs (regenerate, never edit)
models/registry.yaml             discovered local models, slots, policies
models/contracts/                prompt/output contracts (data, not code)
personas/                        human behaviour parameter bundles
game_profiles/_template/         per-game profile, control scheme, handbook
scripts/avd_setup.ps1            AVD + KernelSU-Next + susfs4ksu + NoEmulator bootstrap
scripts/gen_proto.py             regenerate the gRPC stubs
tests/                           unit tests + in-process gRPC integration tests
```

## Verified platform constraints

- **NoEmulator is not an emulator.** It hides emulator artifacts with susfs kernel rules and
  requires **KernelSU-Next + susfs4ksu-lkm-x64 ≥ 0.0.8 on an x86_64 AVD**. It exposes no input or
  capture API; those come from the emulator's gRPC `EmulatorController`.
- **Unreal** documents Android-emulator testing: AVD **≥ 4 GB RAM**, internal storage ≈ 2× the
  packaged game, API 35+ system image, `AndroidFeatures.ini` with `Vulkan=on` and `GLDirectMem=on`;
  x86_64 is required to debug on an x86_64 host.
- **Unity** states it does **not support Android emulators**. The physical-device backend is
  therefore not optional, and every engine × target combination must pass a smoke gate.
- The emulator's touch protocol has **no scheduled delivery**. `Touch.expiration` is slot lifetime
  (120 s default), not a timestamp — event scheduling is host-side and is our responsibility.

## Quick start (P0)

```powershell
# 0. environment
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"

# 1. one-time device bootstrap (prints the manual KernelSU / NoEmulator checklist)
powershell -ExecutionPolicy Bypass -File scripts\avd_setup.ps1 -Launch

# 2. point the daemon at the emulator's gRPC endpoint
$env:GAMETESTER_GRPC_ENDPOINT     = "localhost:8554"
$env:GAMETESTER_GRPC_TOKEN_FILE   = "<token file written by the emulator>"

# 3. smoke gate: boot -> render -> tap -> visible change
.venv\Scripts\testerd doctor

# 4. inspect and drive the device
.venv\Scripts\testerd status
.venv\Scripts\testerd capture --seconds 3 --out capture
.venv\Scripts\testerd latency --samples 15
.venv\Scripts\testerd tap --fx 0.5 --fy 0.8 --hold-ms 60

# 5. perception: live on the emulator, or offline over a capture
.venv\Scripts\testerd perception --seconds 5 --sheet build\live_sheet.png
.venv\Scripts\testerd analyze --dir capture --sheet build\sheet.png

# 6. conformance: run the Unity conformance scene and grade the SDK
.venv\Scripts\testerd conformance --seconds 15 --engine unity --json --out build\conformance.json

# 7. reflex tier: hit moving targets in a headless simulation (exits non-zero below 90 %)
.venv\Scripts\testerd sim-reflex --target both --latency-ms 45

# 8. policy: interrupt a projectile on its spawn frame, keep farming a target meanwhile
.venv\Scripts\testerd sim-policy --seconds 9 --latency-ms 45

# 9. safety: a purchase confirmation is unreachable without an explicit expectation
.venv\Scripts\testerd sim-safety

# 10. calibration: fit deadzone, response curve and minimum hold in under 10 s
.venv\Scripts\testerd sim-calibrate --noise 0.01

# 11. grounding: a wrong coordinate contract must dispatch nothing
.venv\Scripts\testerd sim-grounding --contract-space top_left

# 12. planner: tutorial + level 1 unattended; a softlock retries, backtracks, then aborts
.venv\Scripts\testerd sim-goals
.venv\Scripts\testerd sim-goals --softlock
.venv\Scripts\testerd run-spec game_profiles\_template\run.yaml

# 13. checks: a clean run passes, each failure mode names its check, missing data is inconclusive
.venv\Scripts\testerd sim-checks --case clean
.venv\Scripts\testerd sim-checks --case softlock
.venv\Scripts\testerd sim-checks --case no_data

# 14. coverage: what a run visited, exercised and discovered against the persisted map
.venv\Scripts\testerd sim-coverage

# 15. model: one frame through an OpenAI-compatible endpoint (stub, or llama.cpp / Ollama / vLLM)
.venv\Scripts\testerd model-probe --stub
.venv\Scripts\testerd model-probe --url http://127.0.0.1:8080/v1/chat/completions --model qwen2-vl

# 16. handbook: retrieve a cited section instead of guessing
.venv\Scripts\testerd handbook game_profiles\_template\handbook.md "how many enemies are in level 1" --context

# 17. bench: score a model against a recorded-episode corpus (stub, or a real endpoint)
.venv\Scripts\testerd bench --stub --out bench\results

# 18. models: discover and pair GGUF bundles from a flat folder (no weights loaded)
.venv\Scripts\testerd models scan "C:\Users\brand\.lofiaistudio\models\text"

# 19. probe: grid grounding, inferred coordinate space and JSON compliance
.venv\Scripts\testerd probe --stub

# 20. explore: frontier search from a coverage report; stranded screens are reported, not chased
.venv\Scripts\testerd sim-explore
.venv\Scripts\testerd sim-explore --stranded

# 21. swap: quiesce -> load -> warmup -> atomic swap; --slow breaks the 5 s budget, --broken rolls back
.venv\Scripts\testerd sim-swap
.venv\Scripts\testerd sim-swap --slow
.venv\Scripts\testerd sim-swap --broken

# 22. runtime-plan: the exact llama-server command each discovered bundle would run (no binary needed)
.venv\Scripts\testerd runtime-plan --models "$env:USERPROFILE\.lofiaistudio\models\text"

# 23. defects: crash, ANR, softlock, perf and visual runs; the clean run stays clean
.venv\Scripts\testerd sim-defects

# 24. queue: decisions parked across a swap, replayed FIFO on the new model, dropped stays 0
.venv\Scripts\testerd sim-queue
.venv\Scripts\testerd sim-queue --broken
.venv\Scripts\testerd sim-queue --down

# 25. repro-bundle: one manifest per defect; device artifacts are listed as missing, not omitted
.venv\Scripts\testerd repro-bundle --out out\repro --build demo-42 --device emu-5554
.venv\Scripts\testerd repro-bundle --out out\repro --require-complete   # exit 1 without an emulator

# 26. live: measure SM-7 on real hardware, then probe the one bundle that has a projector
.venv\Scripts\testerd sim-swap --live --models "$env:USERPROFILE\.lofiaistudio\models\text" `
    --bootstrap Qwen2.5-0.5B-Instruct-IQ2_M --target Qwen3.5-2B-UD-Q4_K_XL --port 18085

# the production pair: a text planner model and the 4 B vision model, three swaps each way
.venv\Scripts\testerd sim-swap --live --models "$env:USERPROFILE\.lofiaistudio\models\text" `
    --bootstrap Qwen2.5-0.5B-Instruct-IQ2_M --target Qwen3.8-4B-Q4_K_M `
    --target-mmproj "$env:USERPROFILE\.lofiaistudio\models\text\Qwen3.5-4B.BF16-mmproj.gguf" `
    --repeat 3 --port 18120
# then point the probe at that server's /v1/chat/completions while it runs
.venv\Scripts\testerd probe --url http://127.0.0.1:18085/v1/chat/completions `
    --model Qwen3.5-2B-UD-Q4_K_XL --samples 5 --out probes

# a projector belongs to a size class: attach it explicitly when auto-pairing picked another base
.venv\Scripts\testerd runtime-plan --models "$env:USERPROFILE\.lofiaistudio\models\text" `
    --alias Qwen3.8-4B-Q4_K_M --mmproj "$env:USERPROFILE\.lofiaistudio\models\text\Qwen3.5-4B.BF16-mmproj.gguf"

# 27. bench: a nine-target corpus, then score a running bundle against it
.venv\Scripts\testerd bench --make-corpus out\corpus
.venv\Scripts\testerd bench --corpus out\corpus --url http://127.0.0.1:18085/v1/chat/completions `
    --model Qwen3.5-2B-UD-Q4_K_XL --name Qwen3.5-2B-UD-Q4_K_XL

# 28. ocr-bench: HUD crops with known text; exact match, CER and line recall
.venv\Scripts\testerd ocr-bench --make-corpus out\ocr-corpus
.venv\Scripts\testerd ocr-bench --corpus out\ocr-corpus --url http://127.0.0.1:18110/v1/chat/completions `
    --model MiniCPM-OCR-1_0-Q4_K_M --name MiniCPM-OCR-1_0-Q4_K_M

# 29. slots: resolve the registry's roles against the measurements on disk
.venv\Scripts\testerd slots --models "$env:USERPROFILE\.lofiaistudio\models\text"

# 30. text-bench: text-only JSON tasks; validity and actionability are separate rates
.venv\Scripts\testerd text-bench --url http://127.0.0.1:18140/v1/chat/completions `
    --model Qwen2.5-0.5B-Instruct-IQ2_M --name Qwen2.5-0.5B-Instruct-IQ2_M

# 31. dashboard: one offline page with every number above, plus slots and defects
.venv\Scripts\testerd dashboard --models "$env:USERPROFILE\.lofiaistudio\models\text" --out out\dashboard.html

# 32. persona: sample a human, measure it, calibrate it back, and prove the APM ceiling holds
.venv\Scripts\testerd sim-persona
```

### Commands

| Command | What it proves |
|---|---|
| `testerd status` | the gRPC channel, endpoint and token work |
| `testerd device-check` | adb, connected targets, AVDs and the gRPC endpoint, layer by layer |
| `testerd adb-doctor` | frames are real, sustained and non-blank; a tap changes the screen (adb path) |
| `testerd capture-adb` | real frames over adb as `.npy` + `.png` with a manifest |
| `testerd live` | local live view, scrubber and click-to-tap over adb (FR-10.2/10.4) |
| `testerd doctor` | the target boots, renders, captures, and reacts to a tap |
| `testerd capture` | frame throughput, `seq` gaps, clock offset in one manifest |
| `testerd latency` | gRPC RTT and tap → visual-onset latency with p50/p95 |
| `testerd tap` | multi-touch injection with the release guarantee |
| `testerd perception` | live detections, tracks, state nodes, temporal pyramid |
| `testerd analyze` | the same pipeline over recorded frames, plus a contact sheet |
| `testerd conformance` | handshake, capabilities, rates, echo, perf, marks, vision↔telemetry agreement |
| `testerd sim-reflex` | ≥ 90 % hits on a moving target at 30 fps, latency-compensated, no device needed |
| `testerd sim-policy` | interrupt on the spawn frame, no stuck pointers, farmer target still engaged |
| `testerd sim-safety` | zero purchases without an expectation, panic stop trips and recovers, nothing left pressed |
| `testerd sim-calibrate` | deadzone, response curve and minimum hold fitted within 10 % inside 10 s |
| `testerd sim-grounding` | probe-detected coordinate convention; a mismatched contract dispatches nothing |
| `testerd sim-goals` | tutorial + level 1 unattended; `--softlock` proves retry → backtrack → abort |
| `testerd run-spec` | validates a run DSL file and prints the goal tree, failing fast with the bad key |
| `testerd sim-checks` | pass / fail / inconclusive verdicts from the DSL's four checks, with evidence |
| `testerd sim-coverage` | node and transition coverage, orphans, stranded nodes and dead ends for a run |
| `testerd model-probe` | prompt + image to an OpenAI-compatible model; typed errors, `--stub` for CI |
| `testerd handbook` | ranked handbook sections with citations and a prompt-ready context block |
| `testerd bench` | corpus replay with hit rate, agreement, JSON validity and p50/p95; leaderboard + Pareto |
| `testerd models scan` | GGUF headers, projector/draft pairing, generators excluded, incomplete bundles named |
| `testerd probe` | grid grounding accuracy, inferred coordinate space, JSON validity — refusals count as misses |
| `testerd sim-explore` | frontier search: nearest unvisited screen, path planned, stranded screens reported |
| `testerd sim-swap` | hot-swap timeline: phases, generation, budget; `--live` measures SM-7 on real hardware |
| `testerd runtime-plan` | the llama-server command for every servable bundle, before anything is spawned |
| `testerd sim-defects` | planted crash/ANR/softlock/perf/visual runs, grouped and triaged; SM-6 2/2 |
| `testerd sim-queue` | decisions held across a swap and replayed on the new generation; `--down` shows the backlog |
| `testerd repro-bundle` | a manifest per defect: action trace, log, telemetry, frames, and what a device still owes |
| `testerd ocr-bench` | HUD crops → transcription scored by exact match, CER and line recall |
| `testerd slots` | resolve registry roles against measured candidates; refused bundles carry the number |
| `testerd text-bench` | six text-only JSON tasks; valid vs actionable, plus latency |
| `testerd dashboard` | one offline HTML page: slots, grounding, OCR, text, swaps, defects |
| `testerd sim-persona` | sampled taps/reaction/calibration vs declared, with the APM ceiling enforced |

### Validating the SDKs

All three SDKs are checked against the same schema, without an engine install:

```powershell
# C++ core drift check (canonical → Unreal copy, custom copy)
python scripts\sync_telemetry_core.py --check

# Unity core (15 checks, C# 9)
dotnet run --project engines/unity/validation

# Unreal core (39 checks, C++17, MSVC)
engines\unreal\validation\build.bat

# Custom SDK (23 checks incl. real UDP/TCP loopback)
engines\custom\validation\build.bat

# Wire format for each SDK against packages/telemetry-protocol/schema/v1.json
dotnet run --project engines/unity/validation -- --emit build/samples
.venv\Scripts\python engines\unity\validation\check_schema.py build\samples

engines\unreal\validation\build.bat --emit build\unreal_samples
.venv\Scripts\python engines\unity\validation\check_schema.py build\unreal_samples

engines\custom\validation\build.bat --emit build\custom_samples
.venv\Scripts\python engines\unity\validation\check_schema.py build\custom_samples
```

### Troubleshooting

- **`cannot reach the emulator`** — the emulator must be started with `-grpc <port>`; set
  `GAMETESTER_GRPC_ENDPOINT` to the same port.
- **`UNAVAILABLE … Connection reset`** — a system HTTP proxy is intercepting loopback gRPC. The
  client disables proxies explicitly (`grpc.enable_http_proxy=0`); if you create your own channel,
  do the same.
- **`PERMISSION_DENIED`** — the emulator was started with `-grpc-use-token`; point
  `GAMETESTER_GRPC_TOKEN` or `GAMETESTER_GRPC_TOKEN_FILE` at that token.
- **No frames** — the display may be off. `streamScreenshot` deliberately returns empty images when
  the display is inactive; wake the device first.

## Documentation

- [`docs/SPEC.md`](docs/SPEC.md) — requirements, architecture, interfaces, milestones
- [`docs/adr/`](docs/adr/) — why the big decisions were made
- [`packages/telemetry-protocol/README.md`](packages/telemetry-protocol/README.md) — the engine contract
- [`packages/telemetry-protocol/conformance/CHECKLIST.md`](packages/telemetry-protocol/conformance/CHECKLIST.md) — what an SDK must pass
