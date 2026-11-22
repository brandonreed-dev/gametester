# ADR-014 — Coverage is a run, not the graph

**Status:** Accepted · 2026-11-19

## Context

FR-9.1 asks for "visited nodes / discovered nodes, per-node visit counts, transition coverage, a
report per run, and a graph that persists across runs". The last two together are the hard part: the
graph accumulates everything ever seen, so a run's coverage cannot be read off it — every node in a
persisted graph has, by definition, been visited at least once.

Building the report exposed a real defect in the persisted graph: `_last_node` was in-process state
that a new session inherited from the previous one, so the last screen of run *N* was silently
recorded as the predecessor of the first screen of run *N+1*. One fabricated edge per session, which
would corrupt both the map and any coverage number derived from it.

## Decision

**1. Coverage is tracked beside the graph, not inside it.** `CoverageTracker` wraps a `StateGraph`,
takes a snapshot of its nodes and edges at construction, and records what this run does: nodes,
unique edges, per-node visits, the first node and the time span. `StateGraph`'s serialized format is
unchanged.

**2. Every percentage has a stated denominator:**

| Metric | Definition |
|---|---|
| node coverage | nodes visited this run / nodes known after it (new ones included) |
| transition coverage | distinct edges exercised / `visited × (visited − 1)` |
| new | first observed this run, against the construction snapshot |
| orphan | known node not visited this run |
| stranded | known node with no path from the run's start through known edges |
| dead end | known node with no outgoing edge at all |

Transition coverage deliberately uses the *visited* pairs, not the whole graph: a run cannot be
blamed for not exercising a transition between screens it never reached. Orphans and stranded nodes
are reported instead, because they are the actionable finding ("this screen exists and nothing leads
to it").

**3. A session boundary is explicit.** `StateGraph.new_session()` clears the current screen so the
next observation records no transition. `load()` already implied this; an in-process restart
(rerunning a level from the menu) needs it too.

**4. The report is a value.** `CoverageReport.as_dict()` for JSON and CI, `render()` for a human:
one line per dimension, orphans/stranded/dead ends only when non-empty.

## Consequences

Positive: the fixture is unambiguous — a map learned last session (screens 1–8 chained, plus screen 9
discovered alone), a walk this session:

```
coverage  8/9 nodes (88.9%), 0 new
edges     12/56 possible (21.4%), 5 new, 13 known
run       13 observations over 12.0s
orphans   1      stranded  1      dead ends 1
```

The five new back-edges are exactly the ones the walk discovered, and screen 9 is named as the
orphan, the stranded node and the dead end it is.

Negative: node identity is only as good as the fingerprint clustering threshold — a screen whose
lighting changes enough can split into two nodes and inflate "new nodes"; conversely a threshold that
is too loose merges two screens and hides a transition. Stranded detection is only as good as the
observed edges; it will report a freshly discovered screen as stranded until an edge into it exists.

## Alternatives rejected

| Option | Why not |
|---|---|
| Coverage counters inside `StateGraph` | ties run state to a persisted object; two runs would share a counter |
| Transition coverage over all known edges | punishes a run for not reaching screens it cannot reach yet |
| Treat unvisited as unreachable | conflates "we did not go there" with "we cannot get there"; both are useful, separately |
| Serialize per-run counts into the graph | the graph is a map, not a log; reports are derived values |
| Leave `_last_node` across sessions | one fabricated edge per session (observed), corrupting the map and the numbers |

## Verification

* `tests/test_coverage.py` (11): session boundary and persistence, visit/edge tracking, new-node
  detection, every metric including the single-node and full-coverage edges, serialization, and the
  scenario's declared expectations.
* `testerd sim-coverage` exits 0 only when the report matches the scenario's known-good values.
