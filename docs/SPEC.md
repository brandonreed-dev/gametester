# GameTester — Specification

| | |
|---|---|
| **Status** | Draft v0.1 |
| **Date** | 2026-11-19 |
| **Target machine** | Windows 11 · RTX 4070 Laptop (8 GB VRAM) · 15.5 GB RAM · Ultra 7 155H |
| **Related** | `docs/adr/ADR-001…005` · `packages/telemetry-protocol/` · `models/registry.yaml` |

## 0. How to read this document

Requirements are numbered and testable. Anything marked **[v1]** is in scope for the first
release; anything marked **[later]** is designed for but not built. Numbers in the latency
budget are *estimates to be calibrated*, never assumptions. Platform facts marked
**[verified]** were checked against vendor documentation and the emulator protobuf on
2026-11-19 and are listed in Appendix A–C.

---

## 1. Purpose, scope, non-goals

### 1.1 Purpose

GameTester drives an Android game the way a real player would, on a device that presents as a
real phone, and decides what to do next using local models. It plays games end-to-end, explores
states, verifies behaviour against oracles, and reports defects with reproducible evidence.

### 1.2 Scope [v1]

1. **Execution targets**: rooted x86_64 AVD with NoEmulator artifact masking; physical device
   via scrcpy as a first-class fallback.
2. **Input**: multi-touch, keys, sensors, system actions, delivered as timed gesture programs.
3. **Perception**: timestamped frame stream, target tracking, OCR, state fingerprinting, and a
   multi-resolution temporal buffer.
4. **Cognition**: tiered — sub-10 ms reflex, 1–5 Hz vision-language semantics, async planning.
5. **Timing**: measured end-to-end latency and predictive tapping of moving targets.
6. **Human-likeness**: persona-driven reaction times, motor noise, attention and session behaviour.
7. **Engines**: Unity, Unreal, and custom, via one telemetry wire protocol plus a logcat fallback.
8. **Models**: any locally installed model, discovered and capability-probed, selectable per role.
9. **Control schemes**: tap-only, dual-stick, swipe, drag, rhythm multi-touch, tilt, hybrid.
10. **Verification**: goals, invariants, coverage graph, bug detection, repro bundles, reports.

### 1.3 Non-goals [v1]

- Bypassing **Play Integrity / device attestation**. Masking emulator artifacts is not attestation
  spoofing; if a build requires hardware-backed attestation, use a physical device.
- Testing third-party games. The tool is for builds you own (see §11).
- Cloud device farms, iOS, or web targets.
- Generating game content, art, or code.

### 1.4 Success metrics

| ID | Metric | Target |
|---|---|---|
| SM-1 | Moving-target hit rate, 30 fps synthetic scene | ≥ 90 % |
| SM-2 | End-to-end input latency p95 (measured) | ≤ 85 ms |
| SM-3 | Capture rate sustained | ≥ 55 fps @ 480p RGBA |
| SM-4 | Tutorial + first level completed unattended | 100 % of runs |
| SM-5 | Vision/telemetry agreement (`shadow` mode, release build) | ≥ 97 % |
| SM-6 | Planted-bug detection (deliberately broken build) | 2/2 (crash + softlock) |
| SM-7 | Model swap time (any role) | ≤ 5 s, zero dropped decisions |

---

## 2. Glossary

| Term | Meaning |
|---|---|
| **AVD** | Android Virtual Device (Android Studio emulator). |
| **NoEmulator** | KernelSU module that hides emulator artifacts using susfs kernel rules. Not an emulator, not an input API. |
| **ExecutionTarget** | Anything that renders a game and accepts touch: `avd_x86_64`, `avd_arm_translation`, `physical_scrcpy`. |
| **StateFrame** | One timestamped observation: pixels, detections, UI affordances, fingerprint, optional telemetry. |
| **TPB** | Temporal Pyramid Buffer: hot (0–1 s full fps), warm (1–10 s @5 fps), cold (10–120 s @1 fps + captions). |
| **Contact sheet** | Timestamp-burned grid of warm frames, sent to a VLM as one image. |
| **Reflex tier** | Deterministic + tiny-ONNX path that runs every frame in < 10 ms. |
| **Semantic tier** | VLM that grounds language to screen elements at 1–5 Hz. |
| **Planner tier** | Text LLM that decomposes goals and analyses failures, off the critical path. |
| **Slot** | A named model role (`semantics.primary`, `planner`, …) resolved by requirements. |
| **Bundle** | A loadable model unit: base weights + optional multimodal projector + optional draft head. |
| **ControlScheme** | A named input grammar (primitives + regions + motor parameters + timing limits). |
| **Persona** | A parameter bundle describing a human player's speed, accuracy, attention and habits. |
| **Oracle** | A pass/fail judge: invariant, differential, visual golden, telemetry assertion, or LLM judge. |
| **Input echo** | Game-reported guest-clock timestamp of a received touch/key event. |
| **ClockModel** | Host↔guest clock offset and drift estimate. |
| **Parity** | Agreement between the vision stack and telemetry ground truth on the same run. |
| **Variant A–D** | Build matrix: dev×telemetry, release×telemetry, release×no-telemetry, dev×no-telemetry. |
| **Repro bundle** | Action trace + video + logcat + Perfetto + telemetry + AVD snapshot for a defect. |

---

## 3. Users and scenarios

| ID | User | Needs |
|---|---|---|
| U1 | Solo developer (author) | Author tests in YAML, watch live runs, inspect frames, get repro bundles |
| U2 | CI pipeline | Headless deterministic runs, machine-readable results, no GUI dependency |
| U3 | Release owner | Proof the shipped build was tested: `shadow` parity report, perf numbers, crash-free evidence |

| ID | Scenario | Flow |
|---|---|---|
| S1 | Smoke test | Install build → boot → reach main menu → 3 taps verified → pass/fail in < 3 min |
| S2 | Complete the game | Goal graph from profile → play tutorial → levels → credits; checkpoint per level |
| S3 | Hunt a bug | Coverage-driven exploration for N minutes; every anomaly captured with repro bundle |
| S4 | UX validation | `human` mode with a persona; measure time-to-first-action, deaths, confusion loops |
| S5 | Regression | Replay recorded traces; compare outcomes and perf against a baseline build |
| S6 | Device matrix | Same test across AVD profiles and one physical phone; diff results |

---

## 4. Functional requirements

### 4.1 Execution targets and device realism

| ID | Requirement | Acceptance |
|---|---|---|
| FR-1.1 | `ExecutionTarget` interface with three implementations: `avd_x86_64`, `avd_arm_translation`, `physical_scrcpy`. Boot, install, launch, capture, input, logcat, perf, snapshot, teardown. | All three pass the smoke gate (FR-1.7) on at least one engine. |
| FR-1.2 | Provision an AVD non-interactively: Pixel 8, API 36, `google_apis`, x86_64, **≥ 4 GB RAM**, internal storage ≥ 2× packaged game, `AndroidFeatures.ini` with `Vulkan=on`, `GLDirectMem=on`. | `avd_setup.ps1` creates a bootable AVD from a clean SDK install. |
| FR-1.3 | Install KernelSU-Next + susfs4ksu-lkm-x64 (≥ 0.0.8) + NoEmulator, and **verify** them: root granted, module active, detector app reports no emulator signals. | Detector app clean; failures are reported with the specific signal that leaked. |
| FR-1.4 | Seed a lived-in identity: locale/timezone, Google account state, Android ID, installed app set, contacts/SMS/call log, gallery, Wi-Fi. Deterministic per persona seed. | Re-seeding the same seed yields an identical fingerprint of seeded values. |
| FR-1.5 | Sensor and radio realism: accelerometer/gyro noise, light/proximity, battery drain + temperature, network delay/speed profiles, incoming call/SMS. | A run can inject an interruption at t=X and the game returns to foreground with state intact. |
| FR-1.6 | Performance envelope: constrain cores/RAM/GPU renderer so the target behaves like the low-end reference phone, not the host. | Measured fps within ±10 % of the configured reference profile. |
| FR-1.7 | **Smoke gate** before any run: boots, renders a non-blank frame, responds to a tap with a visual change, telemetry handshake OK (instrumented modes), no crash in logcat. | A run is refused with a specific reason if any check fails. |
| FR-1.8 | Physical target via scrcpy: video stream + control socket, same interface. Required because Unity does not support emulators. | Same test suite runs on a physical phone with no test changes. |

### 4.2 Capture and input

| ID | Requirement | Acceptance |
|---|---|---|
| FR-2.1 | Capture via `streamScreenshot` with `RGBA8888`, scaled to 480p (hot) and 720p (warm on demand), **MMAP transport**. | ≥ 55 fps sustained for 10 min without backpressure. |
| FR-2.2 | Preserve frame integrity: flip bottom-up pixel order, record `timestampUs`, `seq`; expose dropped-frame count. | Dropped frames reported; vertical flip verified by test pattern. |
| FR-2.3 | Two capture modes: continuous stream (reflex) and on-demand PNG (`getScreenshot`) for high-res VLM snapshots. | PNG path never blocks the reflex loop. |
| FR-2.4 | Multi-touch via `sendTouch`: up to 10 identifiers, per-finger pressure, `pressure=0` to release. | Two simultaneous fingers verified in a test app. |
| FR-2.5 | Gesture programs delivered over `streamInputEvent` with host-side pacing (30–120 Hz), so a drag is one program, not N round-trips. | 500 ms drag with 30 move samples arrives as one continuous gesture. |
| FR-2.6 | **Release guarantee**: every touch identifier is released at gesture end, on timeout, and on teardown. | 30-min session leaves zero stuck touches. |
| FR-2.7 | System actions: back, home, recents, rotate, background/foreground, kill, permission grant, settings toggles, `setVmState` pause/resume. | Each action has an integration test. |
| FR-2.8 | `ClockModel`: estimate host↔guest offset and drift from frame timestamps and input echo; expose uncertainty. | Alignment within ±3 ms over a 10-minute run. |
| FR-2.9 | Pause/resume the VM (`setVmState`) for freeze-on-anomaly inspection without losing the session. | Pause, capture 5 frames, resume with no visual discontinuity. |

### 4.3 Perception and temporal buffer

| ID | Requirement | Acceptance |
|---|---|---|
| FR-3.1 | Lock-free single-writer ring buffer of `StateFrame`s (pixels, detections, affordances, fingerprint, telemetry ref) with a monotonic sequence. | No frame loss between capture and reflex for 10 min. |
| FR-3.2 | **Temporal Pyramid Buffer**: hot 0–1 s at full fps; warm 1–10 s @5 fps; cold 10–120 s @1 fps + captions + embeddings. | Buffer exposes windowed queries by time and by count. |
| FR-3.3 | Detector tier for game-specific classes (enemy, projectile, UI button, HUD digit, popup). ONNX, INT8, ≤ 10 ms at 640². | ≥ 90 % mAP@50 on the game's validation frames. |
| FR-3.4 | Multi-object tracker with per-target velocity, acceleration and time-since-first-seen. | Velocity error ≤ 5 % over a 1 s track in the synthetic scene. |
| FR-3.5 | OCR for timers, counters, resource values and dialogs; results cached per unchanged region. | ≤ 2 % CER on HUD numerals. |
| FR-3.6 | State fingerprint (pHash + colour histogram; optional DINOv2-small embedding) driving novelty and clustering. | Duplicate frames cluster at ≥ 0.95 similarity; distinct screens < 0.8. |
| FR-3.7 | UI affordance extraction (bounds + label + enabled) from vision, matched against telemetry affordances when available. | Affordance IoU ≥ 0.8 vs telemetry in `shadow` runs. |
| FR-3.8 | **State graph**: nodes = fingerprint clusters, edges = observed transitions, with visit counts and first/last seen. | Graph survives restart (persisted per game profile). |

### 4.4 Reflex tier (hard real-time)

| ID | Requirement | Acceptance |
|---|---|---|
| FR-4.1 | Reflex inference + solver ≤ 10 ms p95; full tick including decode ≤ 15 ms p95; no dynamic allocation in the hot path. | p95 measured within budget at 30 fps input. |
| FR-4.2 | **Urgency gate** evaluated on the newest frame first; score ≥ threshold emits an immediate interrupt action and aborts the rest of the tick. | Synthetic projectile triggers interrupt within 1 frame. |
| FR-4.3 | **Recency-first history walk**: from newest to oldest, find the event onset; if no onset is found within the hot window or the time budget, defer to the semantic tier. | Onset located within ±1 frame of ground truth. |
| FR-4.4 | **Intercept solver**: constant-velocity WLS and periodic (sinusoid) models; aim point compensates measured latency; hit probability maximized over feasible tap times. | ≥ 90 % hit rate on the moving-target scene (SM-1). |
| FR-4.5 | Infeasible solutions fall back in a fixed order: lead to next phase, camp the apex/dwell point, pre-position, defer. | Fallback never emits a tap in the past. |
| FR-4.6 | Safety gate: rate limit (APM), forbidden regions (e.g., purchase/delete confirmations unless expected), and a panic stop on repeated crashes. | A run cannot exceed the persona APM cap or confirm a purchase by accident. |
| FR-4.7 | Latency model is consulted, never hard-coded; stale models (> 60 s) trigger recalibration or conservative leads. | Stale-model path exercised by test. |

### 4.5 Semantic tier

| ID | Requirement | Acceptance |
|---|---|---|
| FR-5.1 | VLM grounding at 1–5 Hz over the warm tier; must not block the reflex loop (own process/thread, latest-wins queue). | Reflex latency unchanged (±1 ms) with semantic tier saturated. |
| FR-5.2 | **Contact sheets**: warm frames tiled 4×3 with burned-in timestamps and a frame index legend, sent as a single image. | Token count ≤ 1.2× a single-frame prompt at equal resolution. |
| FR-5.3 | Canonical normalisation: all model coordinates converted to `[0,1]` relative to the captured frame; `coord_space` stored per model. | Grounding error measured in pixels; wrong convention detected by probe. |
| FR-5.4 | **Propose → ground → verify**: intent → element grounding → post-action visual check. No raw model coordinate is ever dispatched. | Zero dispatches in tests with a deliberately inverted coordinate contract. |
| FR-5.5 | Confidence gating with abstain: below threshold the loop asks for a second frame, a higher tier, or a no-op. | Abstain path covered by test; no action below threshold. |
| FR-5.6 | Model contracts are data (`models/contracts/*.yaml`) with a generic fallback and one repair retry. | New model usable without code changes (ADR-003 AC-5). |

### 4.6 Planner and goals

| ID | Requirement | Acceptance |
|---|---|---|
| FR-6.1 | Hierarchical goal graph loaded from the game profile, with per-goal verification, timeout, retries and alternative strategies. | Tutorial goal completes unattended (SM-4). |
| FR-6.2 | Test DSL (YAML) covering profile, target, persona, mode, goals, checks and artifact policy. | Schema-validated; invalid DSL fails fast with a precise message. |
| FR-6.3 | Recovery policies: retry with variation, backtrack to last checkpoint, restart level, abort with repro. | Planted softlock triggers backtrack then abort (SM-6). |
| FR-6.4 | Game handbook (Markdown) chunked and embedded for planner context; answers cite the source section. | Planner cites a handbook section for level-specific questions. |
| FR-6.5 | Checkpointing: save game state / AVD snapshot at goal boundaries for cheap replay and bisection. | Restore to a checkpoint in ≤ 20 s. |

### 4.7 Human-likeness

| ID | Requirement | Acceptance |
|---|---|---|
| FR-7.1 | Personas as data: reaction-time distribution, motor noise, attention lapses, exploration bias, APM cap, session habits. | Persona change alters measured behaviour without code changes. |
| FR-7.2 | Reaction time: log-normal, Hick's-law scaling with choice count, fatigue drift across a session. | Measured median within ±15 % of the persona's declared value. |
| FR-7.3 | Motor model: minimum-jerk / sigma-lognormal paths, Fitts's-law durations, Bézier curvature noise, overshoot on fast flicks, tap jitter and hold durations. | Path curvature and tap-duration histograms match the persona spec. |
| FR-7.4 | Session behaviour: reading pauses after transitions, retries after failure, idle breaks, occasional backgrounding, rage-quit threshold. | Idle/retry statistics within ±20 % of spec. |
| FR-7.5 | Two modes: `optimal` (compressed latency for coverage) and `human` (realistic). Human-mode failures are reported as UX findings, not defects. | Report labels each failure with its mode. |
| FR-7.6 | **Calibration from real sessions**: import a recorded play session (touch events + video) and fit a persona. | Fitted persona reproduces the source session's tap-accuracy distribution within 10 %. |
| FR-7.7 | Plausibility guardrails in the scheduler, not the policy: hard APM ceiling, minimum inter-tap interval, no sub-frame bursts. | No run can exceed the ceiling even if a model outputs it. |

### 4.8 Telemetry bridge

| ID | Requirement | Acceptance |
|---|---|---|
| FR-8.1 | Implement wire protocol v1 (`packages/telemetry-protocol/`) for Unity, Unreal and custom engines. | All three pass the conformance checklist. |
| FR-8.2 | Emit a capability descriptor; the host enables features only from declared capabilities. | Host never invents a feature the SDK did not declare. |
| FR-8.3 | Support build variants A–D (dev × telemetry) and report the variant in `hello` and in every report. | Perf runs use variant B; ship validation uses C. |
| FR-8.4 | **Input echo** with platform event timestamps; decompose latency into capture, inference, transport, dispatch and render. | Per-stage breakdown reported with p50/p95. |
| FR-8.5 | `mark` messages become training labels bound to the nearest frame. | Mark → labelled sample appears in the dataset within one episode. |
| FR-8.6 | Graceful degradation: missing bridge, missing capability, silence for 3 s, or protocol mismatch never fails a run. | Kill the bridge mid-run; the session continues and is flagged degraded. |
| FR-8.7 | **Isolation**: the reflex module cannot import telemetry or ingest symbols; enforced by an import-lint test. | CI fails on violation. |
| FR-8.8 | Ingestion budget: emit path allocates nothing per message; telemetry costs < 3 % frame time. | Variant B vs C frame-time delta < 3 %. |

### 4.9 Coverage, oracles and defect detection

| ID | Requirement | Acceptance |
|---|---|---|
| FR-9.1 | State-graph coverage: visited nodes / discovered nodes, plus per-node visit counts and transition coverage. | Coverage report per run; graph persists across runs per profile. |
| FR-9.2 | Feature coverage derived from the game handbook's checklist (levels, menus, mechanics). | Report maps each feature to evidence (frame + timestamp). |
| FR-9.3 | Oracles: invariant, visual golden, differential (vs. baseline build), property-based, telemetry assertion, and LLM judge (lowest trust, rubric + cited frames). | Each oracle has a unit test with a pass and a fail fixture. |
| FR-9.4 | Crash and ANR detection from logcat with signature normalisation and de-duplication. | Planted crash detected and grouped as one defect. |
| FR-9.5 | Softlock detection: no novelty, no goal progress and no state change beyond a per-scene timeout. | Planted softlock detected within the configured timeout. |
| FR-9.6 | Performance regression: frame-time p50/p95, jank count and memory growth vs. baseline with statistical tolerance. | ≥ 10 % regression flagged with confidence. |
| FR-9.7 | Visual defects: flicker, missing sprite, black frame, overlapping HUD, stuck animation. | Seeded visual defect detected in the fixture build. |
| FR-9.8 | **Repro bundle** per defect: action trace, video, logcat, Perfetto, telemetry slice, AVD snapshot, device/build metadata. | Bundle replays to the same failure. |
| FR-9.9 | Severity and triage: defect is classified (crash, block, visual, perf, UX) with confidence and owner hint. | Report groups by class and severity. |

### 4.10 Reporting and CI

| ID | Requirement | Acceptance |
|---|---|---|
| FR-10.1 | HTML report per run: verdict, goal checklist, defect cards, coverage map, latency histograms, model set used. | Opens offline with no external assets. |
| FR-10.2 | Timeline scrubber synchronising frames, actions, telemetry and logcat. | Scrub to any action and see the frame before/after. |
| FR-10.3 | Machine-readable outputs: JUnit XML + JSON summary + Parquet metrics. | CI can gate on JUnit and on perf thresholds. |
| FR-10.4 | Live dashboard: device mirror, current action, latency HUD, goal progress, pause/kill. | < 500 ms UI lag behind the device. |
| FR-10.5 | Artifact retention policy with size accounting and pruning; run aborts before disk exhaustion. | Hard free-space guard refuses a run below the configured threshold. |
| FR-10.6 | Headless mode with no GUI dependency, deterministic exit codes. | Runs on a CI runner with no display. |

### 4.11 Engine SDKs and wire protocol

| ID | Requirement | Acceptance |
|---|---|---|
| FR-11.1 | Ship `packages/telemetry-protocol/` as the authoritative contract: messages, transports, versioning, JSON Schema. | Schema validates every example in the protocol README. |
| FR-11.2 | Three SDKs: Unity UPM package, Unreal `.uplugin`, custom header-only C + Rust crate + C# binding. | Each passes the conformance checklist. |
| FR-11.3 | Capability descriptor gating all optional features; host degrades instead of assuming. | Removing `ui_affordances` disables affordance matching with a warning. |
| FR-11.4 | Conformance suite with a known-signal scene per engine; results recorded per build. | CI blocks an SDK change that regresses conformance. |
| FR-11.5 | Host-side engine adapters: install, launch, deep link, data/OBB push, log tags, symbol lookup, crash signature normalisation. | One command installs and launches each engine's build. |
| FR-11.6 | `logcat` JSON-lines fallback for zero-integration engines. | State reaches the host at ≥ 5 Hz with ordering preserved. |
| FR-11.7 | Telemetry is independent of the development flag (variants A–D). | A release build with telemetry is produced for each engine. |
| FR-11.8 | Engine auto-detection from the APK (native libs, assets) with a manual override. | Wrong detection is overridable in the profile. |

### 4.12 Model registry, service and bench

| ID | Requirement | Acceptance |
|---|---|---|
| FR-12.1 | Discovery providers: `lofiai_dir`, `ollama`, `llama_cpp`, `onnx`, `hf_cache`, `openai_compat`, `manual`. | The 26-file local GGUF folder is discovered with correct pairings. |
| FR-12.2 | GGUF header parsing without loading: architecture, params, quantisation, context, projector requirement. | Header scan of 69 GB of models completes in < 5 s. |
| FR-12.3 | **Bundle model**: base + optional `mmproj` projector + optional `mtp` draft head; incomplete bundles flagged, never crashed on. | `mmproj-Qwythos-9B-v2-BF16.gguf` reports `incomplete_bundle`. |
| FR-12.4 | Content-addressed IDs; duplicate and near-duplicate report. | The 4 B and 9 B duplicate pairs are identified by hash. |
| FR-12.5 | Capability probes: text, JSON, image, multi-image, grounding, coordinate convention, audio, tools, context limit, throughput. Results cached by `(hash, runtime, version)`. | Probe suite runs unattended and caches across restarts. |
| FR-12.6 | **Slot resolver**: requirements + constraints + preference ranking, resolved against installed bundles; composition fallback when no single model qualifies. | Dropping a new GGUF into the folder makes it a candidate with no config edit. |
| FR-12.7 | Runtime adapters: `ollama`, `llama_cpp`, `onnx`, `openai_compat`, `manual`; identical contract across runtimes. | Same bundle scores within tolerance under two runtimes. |
| FR-12.8 | Hot-swap with quiesce → load → warmup → atomic swap (`generation++`); no mid-episode swap in `human` mode. | Swap ≤ 5 s with zero dropped decisions (SM-7). |
| FR-12.9 | Prompt contracts as data, selected by probe results, with a generic fallback and one repair retry. | New model needs no code change. |
| FR-12.10 | **Model Bench** over recorded episodes: grounding, state classification, OCR, action agreement, JSON validity, latency, VRAM, refusal rate; leaderboard + Pareto front. | ≥ 6 bundles scored on one corpus offline (emulator idle). |
| FR-12.11 | `VramBudget`: reserve base + projector + KV estimate; refuse > 7.2 GB; sequential bench mode. | A second 5 GB model is refused with a clear message. |
| FR-12.12 | Fine-tune loop: dataset export → QLoRA/detector training → export GGUF/ONNX → auto-register → bench → promote with a model card. | A distilled model beats its base on the bench and is promoted. |
| FR-12.13 | Out-of-scope assets (image/video generators) are discovered, labelled `unusable_generator`, and excluded from slots. | `qwen-image-2.1` and `Wan2.2-TI2V` never appear as candidates. |

### 4.13 Input abstraction and control schemes

| ID | Requirement | Acceptance |
|---|---|---|
| FR-13.1 | Primitives: `tap`, `multi_tap`, `hold`, `swipe`, `flick`, `drag`, `joystick`, `steer`, `key`, `gamepad_button`, `tilt`, `system`, `wait`, `noop`. | Each primitive has an integration test on a reference app. |
| FR-13.2 | Schemes as data: `tap_only`, `dual_stick`, `swipe_lanes`, `drag_merge`, `rhythm_multitouch`, `tilt_steer`, `hybrid`. | A new game is configured with a profile + scheme, no code. |
| FR-13.3 | Finger-slot allocator (0–9) with exclusivity masks and pinned joystick fingers. | Two sticks plus a tap run simultaneously for 60 s. |
| FR-13.4 | Deadline scheduler with preemption only when a free finger exists; every gesture closes with `pressure=0`. | Zero stuck touches over 30 min. |
| FR-13.5 | Closed-loop verification: confirm the expected effect (telemetry or vision) after every gesture; retry with adjusted parameters instead of blind repetition. | Dead-zone misconfiguration is self-corrected by calibration. |
| FR-13.6 | Scheme calibration probe: fits dead zone, response curve, `min_hold_ms` from input echo in ≤ 10 s. | Fitted values within 10 % of ground truth. |
| FR-13.7 | Scheme auto-detection: circular joystick UI + touch-echo correlation proposes regions; user confirms on a paused frame. | Detection proposes both sticks in the dual-stick reference app. |
| FR-13.8 | Sensor scheme (`tilt_steer`) uses `setSensor` with human smoothing, overshoot and noise. | Steering trace passes the persona's smoothness bounds. |

---

## 5. Non-functional requirements

### 5.1 Latency budget (estimates to calibrate, see §10.2)

| Stage | Target p50 | Target p95 | Source |
|---|---|---|---|
| Frame generation → host receive | 8 ms | 15 ms | `image.timestampUs` + `ClockModel` |
| Decode, flip, resize, upload | 2 ms | 3 ms | instrumented |
| Reflex inference (detector + tracker) | 6 ms | 10 ms | instrumented |
| Intercept + scheduling | 1 ms | 2 ms | instrumented |
| `sendTouch` / `streamInputEvent` RTT | 4 ms | 8 ms | gRPC probe |
| Emulator → guest dispatch | 12 ms | 20 ms | input echo |
| Guest frame boundary (30 fps) | 16 ms | 33 ms | telemetry / visual onset |
| **End-to-end** | **49 ms** | **85 ms** | SM-2 |

### 5.2 Throughput

- Capture ≥ 55 fps sustained at 480p RGBA (SM-3); 720p warm frames on demand.
- Reflex inference + solver ≤ 10 ms p95; full tick ≤ 15 ms p95 at 30 fps input.
- Semantic tier ≥ 1 Hz with a 4 B VLM; planner ≥ 0.2 Hz.
- Dashboard ≤ 500 ms behind the device.

### 5.3 Resource budgets

| Resource | Budget | Enforcement |
|---|---|---|
| VRAM | ≤ 7.2 GB total; one large model resident; AVD on SwiftShader | `VramBudget` refuses over-budget loads |
| System RAM | AVD ≤ 4 GB; single session at a time (15.5 GB host) | session lock |
| Disk | free-space guard (default 10 GB) before a run; retention policy | orchestrator refuses and prunes |
| Data root | `GAMETESTER_DATA_ROOT`, default `H:\GameTester` (43 GB free) with C: fallback | config + guard |
| Telemetry overhead | < 3 % frame time | variant B vs C comparison |

### 5.4 Reliability and thermals

- Laptop GPU/CPU throttling is expected: recalibrate latency continuously; flag drift > 15 %.
- A run must survive: telemetry loss, a dropped gRPC stream, an app restart, a lost ADB device.
- Crash recovery: the orchestrator restarts the target once, then aborts with a repro bundle.
- No run may leave a stuck touch, a running emulator, or a locked snapshot.

### 5.5 Security and privacy

- The telemetry bridge binds to loopback only and requires a per-session token.
- Captured frames and telemetry are local; no upload by default.
- Artifacts may contain game content: retention policy and an explicit export step.
- Secrets (ADB keys, tokens) never enter artifacts; redact on capture.

---

## 6. Architecture

### 6.1 Layers

```
┌────────────────────────────── GameTester ────────────────────────────────┐
│ Dashboard (React)  ◄──── REST + WebSocket ────►  Orchestrator (FastAPI)   │
│                                                   ├─ Goal Engine (DSL)    │
│                                                   ├─ State Graph/Coverage │
│                                                   ├─ Oracles & Bugs       │
│                                                   └─ Store (SQLite/DuckDB)│
│ COGNITION                                                                │
│  Tier 3 Planner   (LLM 8–9 B, 0.2–1 Hz, async, never on critical path)    │
│  Tier 2 Semantics (VLM 2–4 B, 1–5 Hz: grounding, OCR, change detection)   │
│  Tier 1 Reflex    (detector + tracker + policy, 30–120 Hz, < 10 ms)       │
│ PERCEPTION  ring buffer · temporal pyramid · tracker · OCR · embeddings    │
│ MOTOR       humaniser · intercept solver · gesture scheduler               │
└──────────────▲──────────────────────────────────────────┬─────────────────┘
   frames + timestampUs                     sendTouch / streamInputEvent
┌──────────────┴──────────────────────────────────────────▼─────────────────┐
│ EXECUTION TARGET                                                          │
│  avd_x86_64 (gRPC MMAP capture) · avd_arm_translation · physical_scrcpy    │
│  AVD: Pixel 8 · API 36 · x86_64 · KernelSU-Next + susfs4ksu + NoEmulator   │
│  Collectors: logcat · gfxinfo · Perfetto · meminfo · telemetry bridge      │
└───────────────────────────────────────────────────────────────────────────┘
```

### 6.2 Processes and threads

| Process/thread | Responsibility | Rule |
|---|---|---|
| `capture` | gRPC screenshot stream → ring buffer | never blocks; drops oldest |
| `reflex` | detector + tracker + urgency gate + intercept | hard 10 ms budget; no I/O except input emit |
| `semantic` | VLM grounding over warm tier | latest-wins queue; cannot delay reflex |
| `planner` | goal graph, handbooks, failure analysis | async; may take seconds |
| `motor` | gesture scheduler, APM ceiling, release guarantees | sole writer to the input stream |
| `ingest` | telemetry UDP/TCP → timeline | never blocks the game's frame loop |
| `collectors` | logcat, perf, memory | separate tasks with bounded buffers |
| `orchestrator` | lifecycle, goals, oracles, artifacts | owns the session lock |

The reflex thread reads the newest frame by index and never takes a lock the capture thread can
hold for long. Detector inference is the only GPU call on that thread.

### 6.3 Decision loop (recency-first with early exit)

```python
def tick(tpb, latency):
    f0 = tpb.hot[-1]                          # newest frame
    urgency, targets = reflex.score(f0)       # < 10 ms

    if urgency >= URGENT:                     # cut the loop short
        return Action.now(reflex.policy(f0, targets), priority=INTERRUPT)

    onset = None
    for k in range(1, min(K_HOT, len(tpb.hot))):     # walk BACKWARD in time
        if tpb.event_onset(tpb.hot[-k], f0):
            onset = len(tpb.hot) - k
            break
        if tpb.budget_exhausted():                    # wall-clock guard
            break

    if onset is not None:                             # enough history to time a tap
        motion = fit_motion(tpb.hot[onset:])          # const-vel WLS or sinusoid
        t_exec, point = solve_intercept(motion, latency, hitbox=targets.radius)
        if feasible(t_exec):
            return Action.scheduled(t_exec, Tap(point), reason="predictive")
        return Action.fallback(motion, latency)       # lead next phase / camp apex / defer

    return Action.defer_to_cognition(                 # 1–5 Hz, never blocks
        contact_sheet(tpb.warm), tpb.cold_summary())
```

Newest-first answers *"is there something I must do right now?"*. The backward walk answers
*"what is the trajectory and when must the tap land?"*. The semantic tier answers *"what does this
screen mean?"* — at a completely different cadence.

### 6.4 Run modes

| Mode | Build | Bridge | Purpose |
|---|---|---|---|
| `instrumented` | A/B | required | authoring, labelling, latency truth |
| `blackbox` | C | absent | ship-build validation |
| `shadow` | C | present (oracle) | measure vision/telemetry parity |
| `replay` | any | optional | regression over recorded episodes |

---

## 7. Data model and storage

### 7.1 Entities

| Entity | Key fields |
|---|---|
| `Run` | id, test DSL, target, engine, build, variant, mode, persona, model_set, start/end, verdict |
| `Episode` | id, run_id, goal_id, attempt, checkpoint ref, outcome |
| `Step` | t, frame_ref, observation_ref, action, latency breakdown, model_generation, result |
| `Action` | scheme, primitive, params, target_time, finger assignments, intent, confidence |
| `Observation` | frame metadata, detections, affordances, fingerprint, telemetry ref |
| `Defect` | signature, class, severity, first/last seen, repro bundle ref, evidence frames |
| `Goal` | id, description, verify spec, timeout, retries, status |
| `CoverageNode` | cluster id, fingerprint, first/last seen, visits, outgoing edges |
| `ModelBundle` | content hash, alias, files, meta, status, probe results |
| `BenchRun` | corpus hash, bundle id, metrics, runtime, timestamp |

### 7.2 Storage layout

```
$GAMETESTER_DATA_ROOT/
├─ runs/<run_id>/
│  ├─ run.json            verdict, config, model set, latency summary
│  ├─ actions.parquet     every action with target time and outcome
│  ├─ observations.parquet
│  ├─ video.mp4           H.264 screen recording (not raw frames)
│  ├─ frames/             sparse PNG keyframes + defect evidence
│  ├─ logs/               logcat, gfxinfo, perfetto trace
│  ├─ telemetry/          protocol capture (ndjson, compressed)
│  ├─ repro/              bundle for each defect
│  └─ report.html
├─ bench/corpus/          recorded episodes for offline model evaluation
├─ bench/results/
├─ profiles/<game>/       state graph, calibrations, input scheme
└─ models/index.sqlite    bundles, probes, bench scores
```

**Raw frames are never stored continuously** — video plus sparse keyframes only. This is what keeps
a 30-minute run at tens of MB rather than tens of GB.

### 7.3 Retention and disk safety

- Default retention: 14 days or 200 runs, whichever is smaller; defects and their repro bundles are
  exempt until acknowledged.
- Free-space guard: refuse to start a run below `min_free_gb` (default 10); prune oldest runs first.
- Models are **indexed, never copied**. The 69 GB library stays where it is.

### 7.4 Reproducibility

Perfect determinism is not achievable (emulator scheduling, GPU, thermal state). The target is
**statistical reproducibility**:

- Record the `Action` trace with target times and the AVD snapshot at episode start.
- Replay re-injects the same gesture programs; assertions carry tolerances.
- Every `Step` records `model_generation` and the resolved model set, so a behavioural difference
  can be attributed to a model change.
- Seeds are recorded where the game supports them; otherwise N runs per condition with a reported
  confidence interval.

---

## 8. Interfaces

### 8.1 Emulator gRPC (`EmulatorController`)

| RPC | Use in GameTester |
|---|---|
| `streamScreenshot` | primary capture (RGBA8888 + MMAP transport) |
| `getScreenshot` | on-demand high-res frame for VLM snapshots |
| `sendTouch` | discrete taps, holds, multi-touch state |
| `streamInputEvent` | whole gesture programs, paced |
| `sendKey`, `sendMouse`, `injectWheel` | system/navigation and desktop-like targets |
| `setSensor`, `setPhysicalModel` | tilt schemes, sensor noise, thermal realism |
| `setBattery`, `setGps`, `sendFingerprint` | device realism and interruption tests |
| `sendPhone`, `sendSms`, `streamNotification` | interruption and lifecycle tests |
| `streamLogcat` | crash/ANR capture (alternative to adb) |
| `getStatus` | boot state, heartbeat, version |
| `setVmState` | freeze/step for anomaly inspection |
| `setPosture`, `setBrightness`, `setDisplayConfigurations` | form-factor and display variants |

### 8.2 Telemetry protocol

See `packages/telemetry-protocol/README.md` and `schema/v1.json`. The host implements the schema
validator as the single gate for every message.

### 8.3 Test DSL

```yaml
profile: game_profiles/mygame/profile.yaml
target: avd_x86_64
engine: unity
build: {variant: B, apk: builds/mygame-test.apk}
mode: instrumented
persona: casual_35yo
control_scheme: dual_stick

goals:
  - id: finish_tutorial
    description: Complete the tutorial
    verify: {vision: "tutorial complete banner OR level 1 HUD"}
    timeout: 12m
    retries: 2
  - id: clear_level_1
    description: Reach the level 1 results screen
    verify: {event: level_complete, level: level_01}
    timeout: 20m

checks:
  - crash_free: {watch: logcat, patterns: [FATAL EXCEPTION, ANR in]}
  - perf: {metric: frame_time_p95_ms, max: 22}
  - invariant: {no_state_change_timeout_s: 20}
  - visual: {golden: goldens/level_01_hud.png, tolerance: 0.02}

artifacts:
  video: true
  keyframes: on_defect
  telemetry: true
```

### 8.4 REST and WebSocket

| Endpoint | Purpose |
|---|---|
| `POST /runs` · `GET /runs/{id}` · `POST /runs/{id}/stop` | lifecycle |
| `GET /runs/{id}/timeline` | frames, actions, events, telemetry aligned |
| `GET /runs/{id}/report` | HTML report |
| `GET /defects` · `PATCH /defects/{id}` | triage |
| `GET /models` · `POST /models/scan` · `POST /models/probe` | registry |
| `GET /models/bench` · `POST /models/bench` | bench results |
| `POST /models/swap` | slot hot-swap |
| `GET /profiles` · `PUT /profiles/{game}` | game profiles and schemes |
| `WS /live` | device mirror, action feed, latency HUD |

### 8.5 Runtime adapters

| Adapter | Loads | Notes |
|---|---|---|
| `llama_cpp` | GGUF + mmproj + draft heads | preferred: full projector and speculative-decoding control |
| `ollama` | GGUF via Modelfile | convenient; CLI fallback when the HTTP API is late |
| `onnx` | detectors, embedders | TensorRT/CUDA or CPU execution providers |
| `openai_compat` | any local `/v1` server | LM Studio, vLLM, others |
| `manual` | explicit command | escape hatch for unusual runtimes |

---

## 9. Models, prompts and distillation

### 9.1 Tiers and slots

| Slot | Cadence | VRAM ceiling | Job |
|---|---|---|---|
| `reflex.detector` | every frame | 1000 MB | object detection (ONNX INT8) |
| `reflex.policy` | every frame | 400 MB | screen-state/urgency classifier |
| `router` | 5–10 Hz | 1200 MB | cheap triage: "does this frame need the VLM?" |
| `semantics.primary` | 1–5 Hz | 4200 MB | grounding, HUD reading, change description |
| `semantics.fallback` | on demand | 2400 MB | when primary is unavailable or abstains |
| `planner` | 0.2–1 Hz | 6000 MB | goal decomposition, failure analysis, reports |
| `embedder` | 5 Hz / offline | 600 MB | state fingerprints, handbook retrieval |
| `judge` | per report | 4200 MB | rubric-based review with cited frames |

Only one large model is resident at a time. `router` exists so that most frames never reach a VLM.

### 9.2 Registry and bundles

`models/registry.yaml` is the source of truth for *where models live* and *what each slot needs*.
Discovery is decoupled from execution: the registry owns files, runtimes own inference.

Bundle resolution rules:

1. A `.gguf` file is a **base** unless its name matches `mmproj-*` or `mtp-*`.
2. `mmproj-<base-name>*.gguf` pairs with the base whose name it extends; if the base is missing, the
   bundle is `incomplete_bundle` (e.g. `mmproj-Qwythos-9B-v2-BF16.gguf`).
3. `mtp-<base-name>*.gguf` is a **draft head** attached to that base for speculative decoding.
4. Identity is a content hash of the GGUF header plus file size; the alias is cosmetic.
5. Generators (`*image*`, `*TI2V*`, `*video*`) are `unusable_generator`.

GGUF metadata is read from the header without loading weights: architecture, parameter count,
quantisation, context length, and the presence of a vision/audio encoder. This is what makes a flat
folder of 26 files usable in seconds.

### 9.3 Capability probes

| Probe | Output stored in `ModelSpec` |
|---|---|
| text completion | `usable_text`, tokens/s |
| JSON schema | `json_mode`, schema-compliance rate |
| image | `image_input`, vision encoder present |
| multi-image | `max_images` |
| grounding on a labelled grid | `grounding_accuracy`, `coord_space` |
| audio clip | `audio_input` |
| tools / thinking | `tools`, `thinking` |
| context search | `ctx_usable` |
| throughput at fixed resolution | `prefill_tok_s`, `decode_tok_s` |

`coord_space` is one of `absolute_px`, `normalised_1000`, `normalised_1`, `relative_0_1`. Everything
is converted to `[0,1]` at the parser boundary; the motor layer never sees model-native coordinates.

### 9.4 Contracts

```yaml
# models/contracts/generic-grounding.yaml
id: generic-grounding
applies_when: { image_input: true }
output_schema:
  type: object
  required: [action, target, confidence]
  properties:
    action: { enum: [tap, hold, swipe, none] }
    target: { type: object, required: [x, y], properties: { x: number, y: number, label: string } }
    confidence: { type: number, minimum: 0, maximum: 1 }
    reasoning: { type: string, maxLength: 400 }
coord_normalisation: model_declared      # converted to [0,1] after parse
repair: { retries: 1, strategy: json_only }
```

Contracts are selected by probe results, not by model name. A model with no matching contract uses
`generic-grounding`; if it cannot emit valid JSON after one repair, the slot resolver moves on.

### 9.5 Bench

The bench replays **recorded episodes** — no emulator, no GPU contention with the game — and scores
every discovered bundle on: grounding IoU and tap hit rate, state top-1/top-3, OCR CER,
action-intent agreement, JSON validity, p50/p95 latency, VRAM peak and refusal rate. Output is a
leaderboard plus a **Pareto front** over accuracy, latency and VRAM, stored under
`bench/results/<date>/` and surfaced in the dashboard.

Bench rules: sequential execution, `keep_alive=0`, cold and warm latency reported separately, and
the emulator idle so measurements are not contaminated.

### 9.6 Distillation

Instrumented runs produce labelled frames for free (`mark` + telemetry). Export → QLoRA for VLMs or
full fine-tune for detectors → export GGUF/ONNX → auto-register as `custom-*` → bench → promote only
with a written model card (dataset hash, split, hyperparameters, metrics). The long-term goal is a
1–3 ms reflex model that matches VLM intent agreement within 3 points.

### 9.7 Current library mapping (expected, subject to probes)

| Bundle | Expected role | Notes |
|---|---|---|
| `LFM3-Omni-2B-Q4_K_M` + `mmproj-LFM3-Omni-2B` | `semantics.fallback`, `router` | 1.1 GB + 279 MB projector; omni (vision/audio) |
| `d1-Omni-2B-Q8_0` | `semantics.primary` | 1.8 GB, Q8 |
| `Tev1-4B`, `Tev1-08B-Q8` | `semantics.fallback`, `router` | 4.2 GB / 775 MB |
| `gemma-4-E2B/E4B` (QAT UD-Q4) | `semantics.primary` | 2.5 GB / 4.0 GB |
| `Qwen3.5-2B`, `Qwen3.5-4b`, `Qwen3.8-4B` | planner/judge candidates | 1.3 / 3.2 / 2.6 GB |
| `Granite4.2-8B`, `Qwen3.8-9B`, `Qwen3.5-9b`, `Ornith1.5-9B-BF16` | `planner` | 5.0–6.2 GB; sequential only |
| `Qwen2.5-0.5B-Instruct-IQ2_M` | `router` | 314 MB, fastest |
| `embeddinggemma-2-Q8_0` | `embedder` | 296 MB |
| `qwen-image-2.1`, `Wan2.2-TI2V-5B` | excluded | generators |
| `mtp-gemma-4-*` | excluded standalone | draft heads for gemma bases |
| `mmproj-Qwythos-9B-v2` | excluded | orphan projector, base missing |

---

## 10. Calibration procedures

Everything timing-related is measured, never assumed. Calibration artefacts live in
`profiles/<game>/calibration/` and are versioned with the profile.

### 10.1 Clock model

Host and guest clocks differ by an unknown offset plus drift. Using frame timestamps:

```
offset_i = t_host_rx_i - (timestampUs_i / 1000)
offset   = min(offset_i over the last N samples)     # min-filter removes transport jitter
drift    = slope of offset over a 60 s window
```

Input echo refines the guest side: `event_time_ms` is on the guest monotonic clock, so the same
min-filter applied to `(t_host_send - event_time_ms)` yields the dispatch offset used for latency
decomposition. Uncertainty is reported with every timing number; a p95 without a sample count is a
bug in the report.

### 10.2 Latency decomposition

```
L_total = L_capture + L_infer + L_send + L_dispatch + L_frame
L_capture  = t_host_rx - t_frame_gen          (from timestampUs + offset)
L_infer    = instrumented                      (detector + tracker + solver)
L_send     = t_ack - t_send                    (gRPC RTT)
L_dispatch = t_event_guest - t_send - offset   (input echo)
L_frame    = t_frame_boundary - t_event_guest  (telemetry frame clock, else visual onset estimate)
```

**Calibration run:** 30 taps on an instant-feedback surface; fit per-stage distributions; store p50,
p95 and sample count. Recalibrate automatically every 60 s and on a > 15 % drift alarm. On the ARM
translation target, latency calibration is measured but timing assertions are disabled by policy.

### 10.3 Intercept solver

For detections $(t_i, p_i)$ in the hot tier:

- **Constant velocity**: weighted least squares → $p(t) = p_0 + v\,(t - t_0)$.
- **Periodic**: per-axis sinusoid fit (FFT or least squares) → amplitude, frequency, phase.
- **Aim point**: $p_{tap} = p(t_{exec} + L_{land})$, where $L_{land} = L_{send} + L_{dispatch} + L_{frame}$.
- **Feasibility**: require $t_{exec} \ge now + L_{min}$; otherwise fall back in this order — lead to
  the next phase, camp the apex/dwell point where velocity ≈ 0, pre-position, defer.
- **Hit probability**: aim error $\sigma = \sigma_0 + k\lVert v\rVert$ (speed–accuracy trade-off);
  pick the tap time that maximises $P(\lVert e\rVert \le r_{hit})$ rather than the closest point.

Measured success is the only acceptance: ≥ 90 % on the moving-target scene at 30 fps.

### 10.4 Input threshold calibration

A short probe on each new game fits: dead zone, response curve (linear/exponential), `min_hold_ms`
(the shortest hold the game registers), multi-touch independence, and whether the game samples input
per frame or on events. This takes ≤ 10 s and prevents the most common failure mode — a
technically-correct gesture that the game ignores.

### 10.5 Persona calibration from real sessions

Import a recorded human session (`getevent` touch stream + screen recording), then fit:

- reaction time distribution (median, sigma, lapses),
- tap positional error vs. target distance and speed,
- path curvature and duration for swipes,
- inter-action intervals and reading pauses.

The output is a persona file that reproduces the source behaviour within 10 % on the same metrics.
Personas are data; no code changes are needed to add one.

---

## 11. Security, ethics and licensing

1. **Only test builds you own.** The harness includes device-masking capability; using it against
   third-party apps, or to evade anti-cheat in games you do not own, is out of scope and
   unsupported.
2. **NoEmulator is GPL-3.0** and is an **external prerequisite**, installed as a KernelSU module.
   It is never vendored, linked, or redistributed with GameTester binaries. The setup script
   installs and verifies it; licensing obligations stay with the module.
3. **Attestation is not spoofed.** Play Integrity / App Check will still detect a non-certified
   device. If a build requires attestation, use the physical-device target.
4. **Privacy**: frames, telemetry and recordings are local by default. The dashboard binds to
   loopback. Exporting artifacts is an explicit action with a warning about captured content.
5. **Secrets**: ADB keys, bridge tokens and account credentials are redacted from artifacts at
   capture time, not at read time.
6. **Marketplace rules**: automated play must not be used to farm currency, manipulate leaderboards
   or simulate purchases in production builds. Test builds and test accounts only.
7. **Data hygiene**: seeded device identities use synthetic data. No real personal data is planted.

---

## 12. Milestones and acceptance

| Phase | Deliverables | Acceptance criteria |
|---|---|---|
| **P0 — Ground truth** | SDK/AVD bootstrap, KernelSU-Next + susfs4ksu + NoEmulator, gRPC bridge, MMAP capture, multi-touch injection, `ClockModel` | Detector app clean; ≥ 55 fps sustained; tap round-trip verified; clock ±3 ms |
| **P1 — Perception + SDKs** | Ring buffer, TPB, detectors, tracker, fingerprints, three engine SDKs, conformance suite, ingest | All engines conformant; velocity error ≤ 5 %; 10 k labelled frames available |
| **P2 — Reflex + timing** | Urgency gate, recency-first walk, intercept solver, gesture scheduler, latency calibrator, `tap_only` / `dual_stick` / `swipe_lanes` | ≥ 90 % hit rate (SM-1); p95 ≤ 85 ms (SM-2); zero stuck touches in 30 min |
| **P3 — Cognition + models** | VLM tier, contact sheets, planner, goal engine, model registry, probes, bench, hot-swap | Tutorial + level 1 unattended (SM-4); ≥ 6 bundles scored; swap ≤ 5 s (SM-7) |
| **P4 — Human realism** | Personas, session behaviour, `drag_merge` / `rhythm_multitouch` / `tilt_steer`, calibration from recordings | Behaviour within declared distributions; `human` vs `optimal` reported separately |
| **P5 — Coverage + defects** | State graph, oracles, bug detector, repro bundles, dashboard, JUnit/CI | Planted crash + softlock found (SM-6); `shadow` parity ≥ 97 % (SM-5) |
| **P6 — Scale** | Distilled reflex model, parallel targets, physical-device sign-off, trend reports | 10× throughput; distilled model promoted with a model card |

Each phase ends with a demo build, not a document. A phase is not "done" until its acceptance
criterion is reproducible on a clean machine.

**Implementation status (2026-11-19).** P0 is complete. P1's deliverables are implemented and
tested — three engine SDKs (Unity, Unreal, header-only custom) whose wire formats all validate
against the same schema, the C++ core single-sourced with drift detection, the custom SDK exercised
over real UDP/TCP loopback, the perception baseline, and the conformance suite (ingest, ten checks,
live runner, conformance scenes) — with 721 Python tests, 15 C# core tests, 39 Unreal core checks
and 23 custom SDK checks passing. P1's *live* conformance run still needs an engine install.

**Device status (2026-11-20).** adb is installed (Platform-Tools 37.0.1, via WinGet), and
`testerd device-check` finds it even from a shell whose PATH predates the install, because lookup
falls back to the SDK and the WinGet package. A first real target answered: **BlueStacks 5.22 on
`127.0.0.1:6610`, Android 16 / API 36, 960x540 @ 240 dpi**. The adb path is implemented (ADR-041):
`adb-doctor` passes target, boot and screen, captures 19 frames in 5.1 s (**3.73 fps**, luminance std
77.8), and taps a Settings row with a frame delta of 3.40 in **2140 ms**; `capture-adb` wrote 31 real
frames at 5.11 fps, and `testerd live` serves the feed with a scrubber and click-to-tap at 4.0–4.3 fps.
That closes FR-10.2/10.4 for adb targets, but **not P0**: screencap costs 450 ms raw and 715 ms as PNG,
so 55 fps is out of reach on this path. P0's acceptance run, P2's 30-minute soak and reflex-scale
observation still need an emulator started with `-grpc 8554` (the gRPC/MMAP path), and the corpus still
lacks real *game* screenshots. LDPlayer 9 was installed but its VM would not start under the present
hypervisor (Docker/WSL2/VBS active) — a host configuration, not a harness result.

P2's deliverables are implemented: motion fitting (constant velocity + periodic),
latency-compensated intercept solving, a deadline scheduler with pointer ownership, the policy layer
(an urgency gate that aborts the tick, a recency-first onset walk, and deferral when neither
applies), three control schemes (`tap_only`, `dual_stick`, `swipe_lanes`), the safety gate
(forbidden regions with single-use expectations, panic stop), a measured latency model with a 60 s
expiry, and a scheme calibrator that fits dead zone, response curve and minimum hold. Four headless
gates measure them: `sim-reflex` hits **100 % at 45 ms and 90 ms** versus **81.4 %** without
compensation; `sim-policy` interrupts **every projectile on its spawn frame** at 45 ms while still
hitting **5/5 at 120 ms**; `sim-safety` blocks **every** purchase except one explicitly expected tap
and recovers after a panic stop; `sim-calibrate` recovers all three parameters **within 9 %** at
±0.01 response noise (3.3–8.9 % depending on the seed) and finishes in **under 9 s** (ADR-006 …
ADR-010). Remaining for P2: only its
device acceptance — SM-2's p95 ≤ 85 ms and a 30-minute zero-stuck-touch soak.

P3 has started. Grounding contracts are data (`models/contracts/`, PyYAML, generic fallback with
inheritance); a coordinate probe determines whether a model answers top-left or bottom-left and a
pinned contract must agree; `SemanticTier` implements propose → ground → verify with strict parsing
(out-of-range is a parse failure, never a clamp), exactly one repair retry, confidence and
forbidden-target gates, an injected verifier, and a latest-wins queue that never blocks the reflex
thread. `testerd sim-grounding` demonstrates the acceptance: an inverted contract **dispatches
nothing** while a `model_declared` contract auto-corrects (ADR-011).

The planner is implemented as well: a goal tree with data-driven verification (`event`, `vision`,
`all`, `any`), children running before their parents, and a recovery ladder that retries with a new
attempt number, backtracks by re-arming the parent's subtree from a checkpoint, then aborts with a
reproduction record. The run DSL (§8.3) is validated before anything starts, with the offending key
in the message. `sim-goals` completes the tutorial and level 1 unattended (11 s of virtual time) and
`--softlock` proves the ladder: retry, backtrack (`reach_level` runs twice), abort at 60 s with a
repro naming `complete_level` (ADR-012). The DSL's checks execute as oracles: `crash_free`, `perf`,
`invariant` and `visual` evaluate a `RunData` snapshot (logs, metric series, state timeline, named
frames) and return **pass / fail / inconclusive** with evidence — missing data blocks certification
rather than passing silently, and a frozen state timeline is a softlock failure, not an absence of
measurement (ADR-013). The model adapter is implemented: contract-driven prompts, PNG frames
downscaled to the contract's limit, and an OpenAI-compatible `/v1/chat/completions` call over
`urllib` (no new dependency). Transport failures are terminal for the tick; malformed output spends
the contract's repair retry; neither can escape the tier. Loopback bypasses system proxies — the same
trap the gRPC channel hit in P0. An in-process stub exercises the whole path over real HTTP, and
`testerd model-probe [--stub]` sends one frame. No real model was available in this environment, so
grounding quality remains unmeasured; the plumbing is what is proven (ADR-015).

The handbook is implemented as well: heading-path chunks (fenced code excluded, document title
dropped from nested citations), BM25 retrieval and a `context()` block for prompts. Six
representative questions all cite the right section — enemies → Objectives, reload → Known timings,
tutorial input block → Gotchas — and `testerd handbook <file> "<question>" --context` answers from the
CLI (ADR-016).

The bench is implemented: a corpus directory (`corpus.json` plus `.npy`/PNG frames and normalised
labels), sequential timed replay, four outcomes per item (hit / miss / refused / error), all-item
denominators, p50/p95 latency, one JSON record per run, a leaderboard and a Pareto front over hit
rate and p95 (ADR-017). Building it exposed `SemanticAction.normalized` being model-native while the
pixels were canonical; the parser now returns canonical coordinates throughout. The stub bench scores
100 % hit / 100 % JSON / 0 % refusals in ~12 ms per call — the scores only become meaningful with a
real model. Model discovery is implemented: GGUF headers are parsed without loading weights, roles are
recognised by prefix or generator marker, and projectors/draft heads pair by the longest
token-boundary common prefix with guards for size divergence and ambiguity. On the real 69 GB folder
it finds **22 bundles — 19 usable**, attaches one projector and two draft heads, excludes both
generators, reproduces the orphan projector the registry notes had flagged, and accounts for 68.3 GB;
real data also corrected the quantisation enum (`file_type` 29 is IQ2_M). Capability probes are
implemented: a nine-point marker grid measures grounding accuracy, infers the coordinate convention
from the errors instead of assuming it (a bottom-left model scores 100 % *and* reports `bottom_left`),
and counts refusals and out-of-range answers as misses rather than exclusions; a JSON probe reuses the
real parser with paraphrased intents and separates "valid" from "actionable"
(ADR-019). Coverage now drives exploration: `ExplorationPlanner` runs a BFS from the current screen,
scores frontier edges by proximity plus novelty, plans the path to the edge's source, and distinguishes
`unvisited`, `frontier`, `deepen` and `exhausted`; stranded screens are listed, never targeted. The
six-screen scenario reaches 100 % of the reachable map in three moves from three seen screens
(ADR-020). Hot-swap is a slot transaction: quiesce, load, warmup, then `bundle` and `generation`
change together; a bundle that never warms up rolls back to the model that was serving, the 5 s budget
is reported rather than enforced, and a mid-episode swap in human mode is refused in 0.00 s (ADR-021).
Decisions asked while the slot is quiesced are tickets, not calls: parked FIFO, replayed on the
generation that actually serves them, and reported with `dropped: 0` — the second half of FR-12.8
(ADR-024). The tier reaches that queue through `QueuedGroundingModel`, which turns `ground()` into a
ticket and raises `DecisionUnavailable` rather than returning an empty answer; the tier's existing
abstain path then refuses to dispatch, proven both ways (a swap mid-decision, and a dead slot). The
llama.cpp adapter owns one `llama-server` process per slot — spawn, `/health` gate, `/props`
identity, terminate-then-kill — with the launcher and opener injected so it is tested without the
binary, and a process that exits fails the warmup before any 200 on its port is believed (ADR-022).
`runtime-plan` prints the exact command for all 19 servable bundles. Remaining for P3: scoring at
least six real bundles.

Coverage (FR-9.1) is implemented ahead of P5. `CoverageTracker` records a run's visits and edges
against the persistent state graph and reports node coverage, transition coverage over the visited
pairs, new nodes and edges, orphans, stranded nodes (no path from the run's start through known edges)
and dead ends. Building it found a fabricated transition at every session boundary, now fixed with an
explicit `StateGraph.new_session()` (ADR-014). `sim-coverage` demonstrates it on a seeded map: 8/9
nodes, 12/56 transitions, 5 new edges, and screen 9 named as the orphan, the stranded node and the
dead end it is.

Defect detection (FR-9.4…9.9) is implemented too. Logcat is reduced to signatures that survive new
PIDs, addresses and line numbers — `crash:<exception>:<top app frame>`, `anr:<package>:<reason>`,
`native:<signal>:<library>` — and `defect_id` is a hash of the signature, so a repeat groups and the
same bug keeps one id across runs. Four rules read one immutable snapshot: crashes and ANRs, a
softlock that requires input in a frozen window *and* flat progress, p95/memory regressions with a
sample floor, and visual flags from the oracles. Human-mode stalls are filed as UX findings, not
defects (FR-7.5), and a perf comparison without enough samples is a note rather than a pass. The
detector reads real runs through one intake adapter — state timeline, action trace, failed visual
checks and the `frame_time_ms`/`memory_mb` metrics — so the run loop needed no change beyond an
optional timestamp on log lines. The fixture plants one bug per rule plus a clean run and two runs
built from the real recorder and state graph: SM-6 **2/2**, and the clean run stays clean (ADR-023).

Every defect then gets a repro bundle (FR-9.8). The manifest is the artifact: it lists every part —
action trace, log slice, telemetry slice, keyframe timestamps, video, Perfetto trace, AVD snapshot,
metadata — with `present`/`missing` and a reason, plus the replay window and the build/device the run
came from. The three artifacts that need a device are named as missing rather than omitted, so no
partial bundle can pass for a replayable one; `provided=` marks them present when a real run supplies
them, and `complete` becomes true only then. `repro-bundle` writes nine bundles from the fixture and
exits 1 under `--require-complete`, which is the honest answer without an emulator (ADR-025).

The model loop is measured against real hardware (llama-server b12556, CUDA 13.5, RTX 4070 Laptop):
`sim-swap --live` recorded 0.62 s, 1.61 s and 0.91 s for cold load → 2 B swap → swap back, all inside
the 5 s budget, with the identity read from `/props` after each swap (ADR-022). The first real probe —
`LFM3-Omni-2B-Q4_K_M`, the only bundle with a projector — read grounding 66.7 % within 28 px (`weak`,
inferred `top_left`, mean 39.8 px) and JSON **0 %**, because the model copied the prompt's quoted enum
`"tap|hold|swipe|none"` back as a value. Writing the enum in prose with one concrete example took the
JSON probe to 100 % actionable; the prompt's own example is now parsed in a test (ADR-026). Grounding
is a capability reading on a 2 B model, which is exactly what the probe exists to separate from a
harness fault.

The six-bundle bench ran against the same server. `LFM3-Omni-2B-Q4_K_M` (a projector of its own)
scored 22.2 % hit (2/9 synthetic targets) at p50 2037 ms with 100 % valid JSON; three text-only bundles
answered none of the nine image items (`ModelTransportError`, ~2 ms each) and two would not load. With
six projectors in the folder, six vision-capable bundles are now scored on the same corpus — P3's bench
criterion — and the ranking contradicts model size: `Qwen3.8-4B-Q4_K_M` with the 4 B-class projector
leads at **77.8 % / p95 12.3 s**, ahead of `qwen3_8_9B` (55.6 % / 32.9 s), `Qwythos-9B` (55.6 % /
57.6 s) and `Ornith1.5-9B` (33.3 % / 40.6 s); `LFM3-Omni-2B` is the fast floor at 22.2 % / 2.6 s, and
`Qwen3.5-2B` matches its hit rate but returns only 33 % valid JSON. Projectors are bound by `n_embd`,
not by family: the 9 B projector loads with `qwen3_8_9B` while the 4 B one refuses it (`4096 vs 2560`).
Discovery recognises a projector token at either end of a name and matches stems with separators
removed (`mmproj-Ornith-1.5-9B` → `Ornith1.5-9B-BF16`); pairing stays one base per projector, with
`--mmproj` as the explicit override (ADR-018). The next batch of small VLMs did not change the ranking:
`LFM3-VL-2B` and `Qwen3.5-0.8B` return one in-contract answer in nine, `MiniCPM-V-4.7-1B` answers in
pixels with no confidence field (refused — clamping `x = 500` on a 480 px frame would tap a corner), and
`Granite-Vision-3.3-2B` is a **big-endian** GGUF that llama.cpp refuses outright; the header reader now
detects endianness and `runtime-plan` prints the warning beside the command. A run that answered nothing
is `unsupported` — printed with its error count and excluded from the leaderboard and Pareto front,
because a rejected request's 2 ms "latency" used to rank it as a fast trade-off (ADR-027).

OCR has its own bench (ADR-028), because asking a document model for coordinates scores the wrong
task. Four synthetic HUD crops, scored by normalised exact match, character error rate and line
recall: `MiniCPM-OCR-1.0` read all twelve lines exactly (100 %, CER 0.000, p50 7.1 s per crop), the
first task where a local model is simply good. `surya-2` answered with layout JSON (`label`, `bbox`,
`count`) under two different prompts — it behaves as a layout detector in this build and needs a
box-aware bench, so its CER 3.64 is recorded as "produced no text", not as "read badly".

Slot resolution (FR-12.6) then consumes those measurements: `testerd slots` resolves
`semantics.primary` to `Qwen3.8-4B` (77.8 %, 4.55 s warm swap), `semantics.ocr` to `MiniCPM-OCR`
(100 %, 4.27 s), and refuses `Ornith1.5-9B` (6.2 GB), `qwen3_8_9B` (5.4 GB) and `Qwythos-9B` (6.4 GB)
on VRAM plus every text-only bundle on missing vision — each refusal carries the number. Router,
planner and embedder were unresolved for want of evidence, and a text-only JSON bench (ADR-030) closed
two of the three: `Qwen2.5-0.5B` answers all six router/planner-style tasks actionably in 83 ms p50
(inside the router's 120 ms budget) but only 3 of the 4 agreed answers are right, while `Granite4.2-8B`
is 100 % correct at 1.10 s — so the router takes the fast model and the planner takes the accurate one.
LFM3-1.7B returned four empty responses in the first run — later shown to be `reasoning_content` with
an exhausted token budget, not the chat-template fault this document first recorded (ADR-030
correction). With `--reasoning-budget 0` it is 100 % valid and 4/4 correct at 389 ms; `qwen2.5-coder-1.5b`
needs no flag and is 4/4 at 368 ms, so it joins the planner as the first fallback while LFM3 stays
measured-with-a-caveat.
The embedder was measured the same way (ADR-034): nearest-neighbour retrieval over nine screen states
and 36 phrasings puts `nomic-embed-text-v1.5` at 100 % top-1 with a +0.211 mean margin (+0.009 worst),
768-dim and a 25 ms p95 — ahead of `embeddinggemma-2-Q8_0` at 94.4 %, which merges the critical-HUD
pair. `nomic` came from Ollama's blob store, hardlinked into the models folder; `bge-small-en-v1.5`, given
its missing `vocab.txt`, measures the same 100 % top-1 at 2.7 ms with a WordPiece implementation and CLS
pooling (ADR-037), and sits behind nomic because its margins are thinner. `qwen2.5-coder-1.5b`
answers the same four tasks 4/4 in 368 ms and `tev1-0.8b` manages 3/4 in 243 ms (with its reasoning
budget disabled), so the planner gains a measured fallback. The reflex detector is no longer missing —
`Yolo26n` and `Yolo-v10n` load and produce boxes, but at 21 and 25 ms p95 on CPU they miss the 10 ms
budget and the slot refuses them by number (ADR-035); `reflex.policy` still has no measured screen-state
classifier. Eight of ten slots resolve, the tenth being a new `router.decision` slot resolved by
`Julia-1-Q8_0` — a 160 MB non-generative model that answers typed questions with calibrated
probabilities (choice 5/5, Brier 0.0023, p95 44 ms; ADR-036). Pinned aliases that no longer exist are
refused as `not on disk
(pinned alias)`, and the registry's own pins have been reconciled with the folder — including
`embeddinggemma-2` → `embeddinggemma-2-Q8_0` and `nomic-embed-text` → `nomic-embed-text-v1.5`, the names
the files actually have.

The UI corpus (ADR-038) replaced the black-square baseline for grounding and OCR: `testerd ui-corpus`
renders 15 labelled screens with real text, small targets and thumb occlusion, and on it `Qwen3.8-4B`
scores 60 % centre / 93 % inside the control, Ornith-9B 53/73 and Qwythos-9B 27/67 while every sub-2B VLM
fails the JSON contract; `MiniCPM-OCR` reads all 30 crops at 100 % exact with CER 0.000. `sim-novelty`
gives the embedder slot its first consumer and a measured operating point (nomic 0.70, bge 0.80, both
94.4 % state match; ADR-040), and `models/launch.yaml` carries Julia's tokenizer override and LFM3's
reasoning budget (ADR-039).

A second batch of eleven files (ADR-042) changed the answers more than the ranking. `yolov10n_int8`
cannot be measured at all: its quantised convolutions stay `ConvInteger`, which ORT's CPU and Azure
execution providers do not implement, so `reflex.detector` is now refused on **operator support**, not
latency. `rfdetr_nano_quantized` had been failing on the probe's 224 feed (TopK 300 over 196 tokens);
with 640 it runs at 289 ms. `granite-4.2-3b` scores 100 % at 783 ms only with `--reasoning-budget 0`
(otherwise 16.7 %, five `reasoning_only`), `Laya` is 7/8 with Brier 0.0827 at 127 ms — behind Julia —
and KORMo grounds 0/15 on a consistent syntax error (`{"x":500, 470}`) while reading HUD text perfectly
in 62.5 % of eight OCR crops. On the embedder side, `paraphrase-mpnet-base-v2_qint8` reaches 97.2 % at
5.7 ms with the strongest margin measured (+0.263) and enters the pinned order third, ahead of
`embeddinggemma`; `e5-base-v2_O4` is 100 % but 52.8 ms, so it sits last.

The dashboard (FR-10.1) reads those artefacts and never recomputes them: one HTML file, inline CSS, one
small inline script for the stick picker, no external assets, with a section per bench — grounding, OCR,
text-JSON, embeddings, decision models, novelty — the slot
decisions and their refusal reasons, the defect cards, the stick proposals drawn on their paused frame,
and a footer listing every directory it read. `testerd dashboard` over the current artefacts renders 23
grounding runs, 5 OCR runs, 28 text runs, 7 embeddings runs, 3 decision-model runs, 2 novelty runs, 2
swap records, 10
defect rows, 10 slot decisions and 3 stick
proposals into 42 KB. It is a snapshot: the live view (FR-10.4) and the timeline scrubber (FR-10.2)
are now `testerd live` over adb — a local page that polls 480 px JPEGs, walks a 48-frame ring and taps
on click (ADR-041) — while this page remains the offline artefact reader and needs no server.

P4's first half is implemented (ADR-032). A persona is a validated dataclass — log-normal reaction time
with Hick scaling and fatigue drift, Fitts's-law movement, Bézier touch paths with jitter and overshoot —
and `optimal` is the same shape with no noise, so both modes run the same code. Guardrails live in the
scheduler: a rolling-minute APM ceiling and a minimum interval that no model output can exceed, with
every refusal counted. `sim-persona` samples 600 taps and reports the realized sigma 0.6 % off the
declared value, the reaction median 0.8 % off, a calibration round-trip 0.6 % off, and 60 of 300 actions
refused for exceeding the ceiling. The other three schemes are implemented and dispatched by name:
`drag_merge` holds one pointer through a 12-sample Bézier with persona jitter, `rhythm_multitouch`
gives every lane its own finger so simultaneous notes cannot collide, and `tilt_steer` smooths with an
EMA, adds the persona's noise and applies a deadzone before clamping. FR-13.6's calibration probe fits
dead zone, response curve and minimum hold in one pass; FR-13.7's detector proposes both sticks in
88 ms and rejects a decorative ring by echo rather than by vision. `bench-sticks` puts the detector
through twelve rungs — a UI-corpus HUD with text, a button and two minimap decoys, plus translucent,
      faded, ticked, thumb-occluded, blurred, two decoys, three boundary
rows and one unsupported floating joystick — and measures a contrast floor of level 62 on a ~31
background: ring contrast, not frame count, is the limit. What both still need is a real recording and
a real frame; every rung is synthetic.

Caveat: no Unity or Unreal installation exists in this environment, so the engine-facing adapter
files are written against stable APIs but have not been compiled by the engine toolchains. The
protocol cores — the parts that decide what bytes are sent — are compiled and schema-validated, and
the custom SDK's full stack (threads, sockets, JSON) is compiled and exercised end to end.

---

## 13. ADR index

| ADR | Decision |
|---|---|
| [001](adr/ADR-001-telemetry-supervised-vision-actuated.md) | Telemetry supervises, vision actuates; variants A–D; reflex isolation |
| [002](adr/ADR-002-engine-agnostic-wire-protocol.md) | One wire protocol, three engine SDKs, capability descriptor |
| [003](adr/ADR-003-models-are-data.md) | Content-addressed bundles, probed capabilities, requirement-based slots |
| [004](adr/ADR-004-input-abstraction.md) | Primitives + control schemes; scheduler owns safety and release |
| [005](adr/ADR-005-execution-targets.md) | AVD x86_64 primary, ARM translation fallback, physical required for Unity/attestation |
| [006](adr/ADR-006-reflex-tier.md) | Reflex tier split into fit → solve → schedule; measured latency, absolute deadlines |
| [007](adr/ADR-007-policy-order.md) | Urgency gate aborts the tick; recency walk trims the fit; no blind shots at high latency |
| [008](adr/ADR-008-safety-gate.md) | Forbidden regions and panic stop enforced by the scheduler; intent must be explicit |
| [009](adr/ADR-009-latency-model.md) | Measured latency with a 60 s expiry; stale → conservative lead, counted |
| [010](adr/ADR-010-scheme-calibration.md) | Joint fit of dead zone + response curve; minimum hold measured first |
| [011](adr/ADR-011-grounding-contract.md) | Coordinate convention probed, strict parse, latest-wins semantic tier |
| [012](adr/ADR-012-goal-engine.md) | Goal tree, data-driven verification, retry → backtrack → abort ladder |
| [013](adr/ADR-013-checks-are-three-valued.md) | pass / fail / inconclusive; missing data never certifies a run |
| [014](adr/ADR-014-coverage-is-a-run.md) | Run-scoped coverage against a persistent map; session boundaries made explicit |
| [015](adr/ADR-015-model-adapter.md) | OpenAI-compatible chat over urllib; transport errors are terminal, output errors repairable |
| [016](adr/ADR-016-handbook-retrieval.md) | BM25 over heading paths; citations name the section, not the document |
| [017](adr/ADR-017-bench-corpus.md) | Recorded-episode corpus; all-item denominators; no IoU on a point contract |
| [018](adr/ADR-018-model-discovery.md) | GGUF headers for identity; pairing fails closed on size or ambiguity |
| [019](adr/ADR-019-capability-probes.md) | Grid grounding with inferred convention; refusals count as misses |
| [020](adr/ADR-020-frontier-exploration.md) | Frontier search with proximity + novelty; stranded nodes reported, not chased |
| [021](adr/ADR-021-hot-swap.md) | Quiesce/load/warmup/swap as one transaction; budget reported, rollback on failure |
| [022](adr/ADR-022-llama-cpp-runtime.md) | One llama-server process per slot; exit outranks health; injectable launcher and opener |
| [023](adr/ADR-023-defect-detection.md) | Normalised signatures; softlocks must be acted in; human mode files UX findings |
| [024](adr/ADR-024-decision-queue.md) | Decisions are tickets: parked across a swap, FIFO, generation-tagged, never dropped |
| [025](adr/ADR-025-repro-bundles.md) | Manifest-first bundles; missing artifacts are listed with a reason; `complete` is explicit |
| [026](adr/ADR-026-prompt-enums.md) | Enums in prose, one concrete example; the prompt's example must parse |
| [027](adr/ADR-027-unsupported-is-not-a-score.md) | A run that answered nothing is `unsupported`, reported with evidence and not ranked |
| [028](adr/ADR-028-ocr-bench.md) | OCR scored separately: exact match, CER, line recall; prompt-only adapter |
| [029](adr/ADR-029-slot-resolution.md) | Slots resolve from measurements; constraints refuse with the number; unmeasured is refused |
| [030](adr/ADR-030-text-json-bench.md) | Text-only JSON scored on validity *and* actionability; half is the floor for the `json` capability |
| [031](adr/ADR-031-dashboard.md) | The dashboard reads artefacts and never recomputes; one file, no assets, everything escaped |
| [032](adr/ADR-032-personas.md) | Personas are validated data; reaction/movement distributions; guardrails enforce the ceiling |

---

## 14. Appendices

### A. Verified emulator gRPC surface (2026-11-19)

Source: `android/android-grpc/services/emulator-controller/proto/emulator_controller.proto`,
branch `emu-master-dev`.

| Fact | Detail | Consequence |
|---|---|---|
| Capture | `streamScreenshot(ImageFormat) → stream Image`; formats PNG / RGBA8888 / RGB888 | Use RGBA8888; PNG streaming is CPU-intensive per the proto's own comment |
| Scaling | `ImageFormat.width/height` scale preserving aspect ratio | Request 480p for hot, 720p for warm |
| Transport | `ImageTransport.MMAP` writes frames to a shared-memory/mmap handle | Removes gRPC serialisation cost at 30–60 fps |
| Frame metadata | `Image.seq` (may skip), `Image.timestampUs` (Unix µs at generation, **pre-copy**) | Dropped-frame detection and capture-latency measurement |
| Pixel order | "left to right and bottom up" | **Must flip vertically** |
| Touch | `TouchEvent{repeated Touch touches}`; up to **10** concurrent; `pressure=0` releases | Multi-touch joystick + tap; release guarantee is mandatory |
| Touch expiry | `Touch.expiration` is **slot lifetime** (120 s default, `NEVER_EXPIRE`), **not** scheduling | Event scheduling is host-side; must be implemented |
| Input stream | `streamInputEvent(stream InputEvent)` accepts key/touch/mouse/pen/wheel | Deliver whole gesture programs instead of N unary calls |
| Keys | `sendKey(KeyboardEvent)` with Usb/Evdev/XKB/Win/Mac code types | System navigation and keyboard-driven targets |
| Device realism | `setSensor`, `setPhysicalModel`, `setBattery`, `setGps`, `sendFingerprint`, `sendPhone`, `sendSms`, `setPosture`, `setBrightness`, `setDisplayConfigurations`, `streamNotification` | Interruption, tilt, thermal and form-factor testing |
| Lifecycle | `getStatus` (booted, uptime, heartbeat), `setVmState`, `streamLogcat` | Smoke gate and freeze-on-anomaly |
| Display inactive | `getScreenshot`/`streamScreenshot` return empty images | Capture loop must handle empty frames |
| Stability note | The proto marks the service "experimental… may change without notice" | Pin the emulator version per release; vendor the `.proto` |

### B. AVD build recipe

1. Install Android SDK command-line tools; accept licences; `sdkmanager` installs
   `platform-tools`, `platforms;android-36`, `system-images;android-36;google_apis;x86_64`,
   `emulator`, `build-tools;36.0.0`.
2. Create the AVD: Pixel 8 hardware profile, **4 GB RAM**, 4 cores, internal storage ≥ 2× the
   packaged game, `hw.gpu.mode=swiftshader_indirect` (frees the GPU for inference).
3. Add to `~/.android/AndroidFeatures.ini`: `Vulkan=on`, `GLDirectMem=on`.
4. Boot with `-no-window -no-audio -no-boot-anim -grpc <port> -grpc-use-token -no-snapshot-save`
   during automation; take a snapshot after first boot for fast resets.
5. Install KernelSU-Next, then `susfs4ksu-lkm-x64` (≥ 0.0.8), then the NoEmulator module.
6. Run the detector app; require zero signals. Seed the device identity; re-run the detector.
7. Run the gRPC smoke test: capture 60 frames, verify timestamps and vertical flip, inject a tap,
   verify the visual change, confirm telemetry handshake if instrumented.

### C. Engine matrix (verified 2026-11-19)

| | Unity | Unreal | Custom |
|---|---|---|---|
| Emulator support | **Officially not supported** ("Unity doesn't support Android emulators") | **Officially documented** (Android Emulator page) | N/A |
| AVD RAM | not documented | **≥ 4 GB** | as needed |
| AVD storage | not documented | ≈ **2× packaged game** | as needed |
| System image | 8.0+ (API 26) for Unity generally | API **35+**; older images require x86-64 | as needed |
| ABI for emulator | x86_64 build; validate per project | x86_64 for desktop debugging; API 35+ images support arm64 | build x86_64 |
| Graphics config | Vulkan/GLES 3.1+ | `AndroidFeatures.ini`: `Vulkan=on`, `GLDirectMem=on` | engine-specific |
| Telemetry form | UPM package, `GAMETESTER_TELEMETRY` define | `.uplugin`, `-DGAMETESTER_TELEMETRY=1` | header-only C / Rust / C# |
| Frame timing | `FrameTimingManager` | `FPlatformTime`, `FApp::GetDeltaTime` | caller's loop |
| Input echo | `Touch.time` (legacy/EnhancedTouch) | `FPointerEvent::GetEventTimestamp()` | caller's input layer |
| Shipping concern | IL2CPP AOT for the sender thread | RHI thread affinity; ticker on game thread | none |
| Sign-off target | physical device required | AVD acceptable, physical recommended | AVD acceptable |

**Policy consequence:** a run record must always state engine × target, and Unity runs on an AVD are
marked `unsupported-by-vendor` even when they pass, so nobody mistakes a green result for vendor
support.

### D. Current local model inventory (2026-11-19)

Folder: `C:\Users\brand\.lofiaistudio\models\text` — 26 files, **69 GB**, flat.

| File | Size | Kind | Registry status |
|---|---|---|---|
| `d1-Omni-2B-Q8_0.gguf` | 1.8 GB | omni | candidate |
| `LFM3-Omni-2B-Q4_K_M.gguf` + `mmproj-LFM3-Omni-2B-Q4_K_M.gguf` | 1.1 + 0.28 GB | omni bundle | candidate |
| `LFM3-1.7B-Q8_0.gguf` | 1.8 GB | text | candidate |
| `Tev1-4B.gguf` / `Tev1-08B-Q8.gguf` | 4.2 / 0.78 GB | text (probe) | candidate |
| `gemma-4-E2B-it-qat-UD-Q4_K_XL.gguf` | 2.5 GB | multimodal (probe) | candidate |
| `gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf` | 4.0 GB | multimodal (probe) | candidate |
| `gemma4-v2-Q4_K_M.gguf` | 6.9 GB | text/multimodal (probe) | candidate |
| `Qwen3.5-2B-UD-Q4_K_XL.gguf` | 1.3 GB | text | candidate |
| `Qwen3.5-4b.gguf` / `Qwen3.5-9b.gguf` | 3.2 / 6.2 GB | text | candidate |
| `Qwen3.8-4B-Q4_K_M.gguf` / `qwen3_8_4B.gguf` | 2.6 / 2.6 GB | text | **duplicate candidates** |
| `Qwen3.8-9B-Q4_K_M.gguf` / `qwen3_8_9B.gguf` | 5.4 / 5.4 GB | text | **duplicate candidates** |
| `Granite4.2-8B.gguf` | 5.0 GB | text | candidate |
| `Ornith1.5-9B-BF16.gguf` | 5.3 GB | text | candidate (BF16, heavy) |
| `Qwen2.5-0.5B-Instruct-IQ2_M.gguf` | 0.31 GB | text | candidate (router) |
| `embeddinggemma-2-Q8_0.gguf` | 0.30 GB | embedder | candidate |
| `mmproj-Qwythos-9B-v2-BF16.gguf` | 0.88 GB | projector only | **incomplete bundle** |
| `mtp-gemma-4-E2B-it-Q4_0.gguf`, `…E4B…`, `…E4B…-2.gguf` | — | draft heads | excluded standalone |
| `qwen-image-2.1-Q4_K_M.gguf` | 4.0 GB | image generator | excluded |
| `Wan2.2-TI2V-5B-Q4_K_M.gguf` | 3.2 GB | video generator | excluded |

Notes: two 4 B and two 9 B Qwen files look like the same weights under different names — content
hashing decides, potentially reclaiming ~16 GB. `Ornith1.5-9B-BF16` and `Qwen3.8-9B` cannot coexist
in 8 GB VRAM; bench them sequentially.

### E. Risks and open issues

| ID | Risk | Impact | Mitigation | Status |
|---|---|---|---|---|
| R-1 | Unity on AVD is vendor-unsupported | Runs may break without notice | Smoke gate, physical target required for sign-off | Accepted |
| R-2 | arm64-only builds → ARM translation | Timing tests invalid | Detect ABI, route to translation target, disable timing assertions | Open |
| R-3 | 8 GB VRAM contention (AVD + model + game) | OOM or thrash | SwiftShader AVD, one large model, `VramBudget` refusal | Open |
| R-4 | Laptop thermal drift | Latency model decays | Continuous recalibration, drift alarm | Open |
| R-5 | Non-determinism | Flaky assertions | Statistical oracles, tolerances, N-run confidence | Accepted |
| R-6 | VLM hallucination | Wrong taps | Propose→ground→verify, confidence gate, forbidden actions | Open |
| R-7 | Telemetry perturbs measurement | Misleading perf | Variant B/C delta budget (< 3 %) | Open |
| R-8 | Play Integrity / attestation | Emulator path unusable | Physical device, debug/license-tester build | Accepted |
| R-9 | 46 GB free on C: | Disk exhaustion mid-run | `GAMETESTER_DATA_ROOT` on H:, free-space guard, retention | Open |
| R-10 | Duplicate model weights | Wasted disk, bench confusion | Content-hash dedupe report | Open |
| R-11 | Emulator gRPC marked "experimental" | API drift | Vendor the `.proto`, pin emulator version, contract tests | Accepted |
| R-12 | Unity IL2CPP threading in the SDK | Crashes on some devices | Sender thread with no managed allocations; conformance soak | Open |
| R-13 | Unreal RHI/thread affinity | Stalls or crashes | Ticker on game thread, non-blocking socket send | Open |
| R-14 | Scheme misconfiguration | Game ignores input | Calibration probe + closed-loop verification | Open |

**Open questions for implementation kickoff**

1. Which engine gets the first end-to-end vertical slice? (Recommended: the one with the most
   mature test build.)
2. Is a physical test phone available now, or does it need to be procured before P2?
3. One game profile per game, or per level for large games?
4. Should `shadow` parity be a hard release gate from P5 onward, or advisory for the first release?

