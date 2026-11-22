# ADR-020 — Explore the frontier, not the map

**Status:** Accepted · 2026-11-19

## Context

Coverage (ADR-014) says what a run has seen; the planner (ADR-012) needs a *next* goal. The gap
between them is a policy: given a state graph, a current screen and what this run has visited, where
should the tester go?

The graph is a map of *observed* transitions, so "unknown" has two distinct meanings that must not be
confused: a screen that is **reachable but unvisited** (walk to it) and a screen that is **known but
stranded** (no observed path — walking is impossible, so chasing it is not a plan).

## Decision

**1. Frontier search over known edges.** BFS from the current node; candidates are edges whose
destination has not been visited this run.

**2. A candidate's score is proximity plus novelty**

```
score = 1 / (1 + distance_to_source) + 0.5 / (1 + prior_visits_of_target)
```

so the nearest frontier wins, and among equally close ones the screen seen least often wins. Ties
break on distance, then node id — the same graph always yields the same plan.

**3. Three outcomes, named:**

| Kind | Meaning |
|---|---|
| `unvisited` | the edge leaves the current screen |
| `frontier` | the edge leaves a screen some distance away; `path` walks there first |
| `deepen` | everything reachable is visited; revisit the least-visited reachable screen |
| `exhausted` | nothing reachable is left; stranded nodes are listed in the reason |

**4. Stranded nodes are reported, never targeted.** If a node has no path from the current one through
known edges, no walk reaches it; the reason string names them so a human can decide whether to
restart the game from a different entry point.

**5. The result is a value the planner can consume:** kind, target node, the edge to take, the path to
its source, score and a human-readable reason.

## The scenario

A six-screen map (`1→2→4→1`, `1→3`, `3→5`, `5→6`) with a run that has seen 1, 2 and 4 and stands on 4:

```
frontier  node 4  1->4  path [3, 1]   node 4 has not been visited this run (1 edge away)
unvisited node 5  4->5  path [4]      node 5 has not been visited this run (0 edges away)
unvisited node 6  5->6  path [5]      node 6 has not been visited this run (0 edges away)
→ 3 steps, 6/6 reachable screens visited (100%)
```

Add a screen discovered in its own session with nothing linking to it, and the run still finishes at
100 % of the reachable map, with that screen listed as stranded and never targeted.

## Consequences

Positive: three moves instead of a random walk, and the plan explains itself ("1 edge away", "fewest
visits"). The policy is pure and deterministic, so a coverage regression is a failing test rather than
a flaky run.

Negative: the policy can only walk **known** edges. A screen reachable only through an undiscovered
transition cannot be found by it — discovering new edges needs trying unvisited *actions* on visited
screens, which is the semantic tier's job. `deepen` nudges toward that by revisiting the least-visited
screen, but it is not a substitute for action-level exploration.

## Alternatives rejected

| Option | Why not |
|---|---|
| Random walk | no coverage guarantee, and no way to explain a choice |
| Depth-first | follows one branch to its end; ignores nearer frontiers |
| Plan over all node pairs | O(n²) work to answer a question BFS already answers |
| Chase stranded nodes | there is no path; the attempt would look like a stuck run |
| Score by node degree | prefers hubs over novelty; the destination is what matters |

## Verification

* `tests/test_explorer.py` (11): unvisited vs frontier vs deepen vs exhausted, novelty tie-breaks,
  stranded reporting, path correctness, determinism, the two scenarios, and the CLI exit codes.
* `testerd sim-explore` (and `--stranded`) reach 100 % of the reachable map in three steps.
