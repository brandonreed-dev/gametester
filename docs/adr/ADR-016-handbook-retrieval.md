# ADR-016 — Retrieve the handbook lexically, and cite the section

**Status:** Accepted · 2026-11-19

## Context

FR-6.4 asks for the game handbook to be "chunked and embedded" for planner context, with answers
citing the source section. The acceptance is a citation for a level-specific question — not an
embedding. No embedding model is available here, and adding one just to answer "how long does reload
take" would make a deterministic feature depend on a model runtime.

Two facts about handbooks shaped the design:

* **The heading path is the citation.** "Per Gotchas for automation: the tutorial tooltip blocks
  input for 600 ms" is checkable; a paraphrase is not.
* **The document title is not a section.** Citing "My Game — tester handbook > Objectives" on every
  hit is noise that buries the useful part.

## Decision

**1. Split on headings, excluding fenced code.** A `#` inside a code fence is a comment, not a
heading. Sections with no body of their own (a parent heading immediately followed by a child)
produce no chunk.

**2. Citations are the section path, with the document title dropped** when a section sits below it.

**3. Chunks pack paragraphs up to `max_chars` (600)**, splitting over-long paragraphs on sentence
boundaries and then hard-splitting. Every chunk carries its full heading path.

**4. BM25 scores the query** (k1 1.5, b 0.75) over lower-cased alphanumeric tokens with a small
stopword list; heading tokens are counted twice so "pause" matches the Pause section even when the
body says RESUME. Ties break on chunk order, so results are deterministic.

**5. `context()` is the prompt-facing API:** `[Section]` blocks with excerpts, trimmed to a byte
budget — **trimmed, not dropped**. The first version dropped a hit whose section was longer than the
budget, which meant a valid question returned an empty context at `max_chars=200`.

**6. `search()` is the seam for an embedding scorer**, if one ever exists: same signature, same
`Retrieval` shape, same citations.

## Consequences

Positive: six representative questions all cite the right section — enemies → Objectives, reload →
Known timings, tutorial input block → Gotchas, leaving pause → Screen map, aim dead zone → Gotchas,
opening settings → Coverage checklist — and the template's nine sections are all reachable.

Negative: retrieval is lexical, so a synonym the handbook does not use will miss ("HP" vs "health",
"lag" vs "frame time"). The remedy is a better scorer behind `search`, not a longer stopword list.
Splitting mid-section loses any context that was only implied by the previous paragraph.

## Alternatives rejected

| Option | Why not |
|---|---|
| Embed the whole handbook with a model | a model dependency for a deterministic lookup |
| Stuff the whole file into every prompt | context bloat, no citation, worse answers |
| Paragraph as the retrieval unit | loses the heading, and the heading is the citation |
| TF-IDF cosine | no length normalisation; long sections win on size alone |
| Threshold scores to "reject" weak matches | BM25 scores are not calibrated; an empty result for gibberish already happens |

## Verification

* `tests/test_handbook.py` (18): heading paths and title dropping, code-fence exclusion, chunk
  budgets, empty documents, six targeted queries, determinism, stopword handling, and the context
  trim-vs-drop behaviour.
* `testerd handbook <file> "<question>" --context` prints ranked citations and the block; it exits 1
  when nothing matches.
