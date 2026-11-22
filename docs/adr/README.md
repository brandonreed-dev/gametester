# Architecture Decision Records

| ADR | Title | Status |
|---|---|---|
| [001](ADR-001-telemetry-supervised-vision-actuated.md) | Telemetry-supervised, vision-actuated testing | Accepted |
| [002](ADR-002-engine-agnostic-wire-protocol.md) | One wire protocol, three engine SDKs | Accepted |
| [003](ADR-003-models-are-data.md) | Models are data: bundles + probed capabilities | Accepted |
| [004](ADR-004-input-abstraction.md) | Input abstraction: primitives + control schemes | Accepted |
| [005](ADR-005-execution-targets.md) | Execution targets: AVD x86_64, ARM translation, physical | Accepted |
| [006](ADR-006-reflex-tier.md) | Reflex tier: fit, then solve, then schedule | Accepted |
| [007](ADR-007-policy-order.md) | Policy order: urgency, then recency, then defer | Accepted |
| [008](ADR-008-safety-gate.md) | Safety is a gate every action passes, not a policy convention | Accepted |
| [009](ADR-009-latency-model.md) | Latency is a measurement with an expiry date | Accepted |
| [010](ADR-010-scheme-calibration.md) | Calibrate the scheme; never trust the profile's stick numbers | Accepted |
| [011](ADR-011-grounding-contract.md) | No coordinate leaves the semantic tier without a probe | Accepted |
| [012](ADR-012-goal-engine.md) | The planner is a state machine, and recovery is a ladder | Accepted |
| [013](ADR-013-checks-are-three-valued.md) | Checks are three-valued; a verdict is not a checklist | Accepted |
| [014](ADR-014-coverage-is-a-run.md) | Coverage is a run, not the graph | Accepted |
| [015](ADR-015-model-adapter.md) | The adapter speaks the protocol models already speak | Accepted |
| [016](ADR-016-handbook-retrieval.md) | Retrieve the handbook lexically, and cite the section | Accepted |
| [017](ADR-017-bench-corpus.md) | The bench is a corpus, not a model zoo | Accepted |
| [018](ADR-018-model-discovery.md) | Discovery reads headers and refuses to guess pairings | Accepted |
| [019](ADR-019-capability-probes.md) | Probe with a synthetic grid, and report the denominator | Accepted |
| [020](ADR-020-frontier-exploration.md) | Explore the frontier, not the map | Accepted |
| [021](ADR-021-hot-swap.md) | A swap is a transaction, not a restart | Accepted |
| [022](ADR-022-llama-cpp-runtime.md) | One process per slot; a dead process outranks a 200 | Accepted |
| [023](ADR-023-defect-detection.md) | A defect is a claim with a signature and a witness | Accepted |
| [024](ADR-024-decision-queue.md) | A decision is a ticket, not a call | Accepted |
| [025](ADR-025-repro-bundles.md) | A repro bundle is a manifest, and "missing" is a status | Accepted |
| [026](ADR-026-prompt-enums.md) | Say the enum in prose, show one example | Accepted |
| [027](ADR-027-unsupported-is-not-a-score.md) | Unsupported is not a score; it is reported, not ranked | Accepted |
| [028](ADR-028-ocr-bench.md) | OCR is a bench of its own: text, CER and line recall | Accepted |
| [029](ADR-029-slot-resolution.md) | A slot is a budget, not a favourite | Accepted |
| [030](ADR-030-text-json-bench.md) | Valid is not actionable: text-only JSON scored on two rates | Accepted |
| [031](ADR-031-dashboard.md) | One page from the artefacts, not a service | Accepted |
| [032](ADR-032-personas.md) | Human-likeness is data, and plausibility is enforced | Accepted |
| [033](ADR-033-stick-detection.md) | Stick detection: geometry proposes, echo disposes, a human confirms | Accepted |
| [034](ADR-034-embeddings.md) | An embedder is measured by retrieval, and its floor is a number | Accepted |
| [035](ADR-035-onnx-measurement.md) | ONNX models are measured by records, and 10 ms is not renegotiated | Accepted |
| [036](ADR-036-decision-models.md) | Some models are decisions, not dialogue | Accepted |
| [037](ADR-037-onnx-embeddings.md) | A tokenizer is half the model | Accepted |
| [038](ADR-038-ui-corpus.md) | The corpus is the benchmark | Accepted |
| [039](ADR-039-launch-flags.md) | Per-model launch flags belong in data, not in a special case | Accepted |
| [040](ADR-040-novelty.md) | Novelty is the embedder's first job, and its threshold is high | Accepted |
| [041](ADR-041-adb-device-path.md) | Third-party emulators through adb: functional gate, live view, scrubber | Accepted |
| [042](ADR-042-model-batch-two.md) | Second model batch: int8 does not mean runnable | Accepted |

## Template

````markdown
# ADR-NNN — Title

**Status:** Proposed | Accepted | Superseded by ADR-XXX · YYYY-MM-DD

## Context
What forces are at play? Which facts were verified, and where?

## Decision
What we will do, stated so it can be implemented and tested.

## Consequences
Positive, negative, and the risks we accept.

## Alternatives rejected
Table of option → why not.

## Verification
Acceptance criteria that prove the decision holds.
````

## Rules

1. One decision per ADR; if it needs "and", split it.
2. Record **verified** platform facts with their source, so future readers know what was checked
   versus assumed.
3. Every ADR ends with testable acceptance criteria.
4. Superseding an ADR means writing a new one and linking both ways — never editing history.
