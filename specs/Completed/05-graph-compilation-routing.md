---
spec: 5
title: LangGraph compilation, cyclic correction edge, and the 3-loop bound
status: done
---

# Spec 05 — State Graph Compilation & Edge Routing

**Phase:** 5/6 · **Effort:** M
**Depends on:** specs 02 (state), 03 (writer nodes), 04 (validation node)

## 1 Why now

Four working node functions are not a system. This phase is where the correction cycle — the feature
that distinguishes ResumeGraph from a prompt chain — actually exists: errors found by Agent 4 flow
back into Agents 2 and 3, which fix exactly what was named, and the whole thing is re-checked.

It also carries the system's only termination guarantee. A cyclic graph with an LLM-driven exit
condition can run forever; the exit condition here is `loop_count >= 3`, evaluated in one router
function. That bound is the difference between a bad generation costing 90 seconds and costing an
unbounded number of local-cluster minutes with no output.

## 2 What

`src/graph.py`: node registration, edge topology, the `route_after_validation` conditional edge, and
a compiled graph exported for `main.py`.

### OUT of scope (load-bearing — do not silently expand)

- **New node behavior.** This phase wires existing functions. If a node needs a change to be
  wirable, that is a finding to fix in its own spec, not a patch applied here.
- **The compiler and the entry point.** Spec 06. The graph's terminal edge goes to `END`; `main.py`
  compiles the document from the final state. The graph produces state, not files — keeping I/O out
  of the graph is what lets the whole pipeline be run and inspected without writing anything to
  disk.
- **Checkpointers, threads, or persistence.** One process, one run, no resume. Spec 02 already ruled
  this out; restating it here because `StateGraph.compile()` is exactly where someone adds a
  checkpointer "since it's one argument".
- **Parallel node execution.** Sequential. Same reasoning as spec 03: determinism first.
- **Human-in-the-loop interrupts.** An interrupt before output would be a reasonable feature and is
  not this feature. Its own spec if wanted.
- **Raising the loop bound, or making it adaptive.** 3 is the specified bound. If three passes
  cannot fix a resume, the correct behavior is to emit what exists and surface the outstanding
  errors to the human — not to keep grinding.

## 3 Design

### Topology

```
START
  → keyword_extractor        (Agent 1)
  → resume_tailor            (Agent 2)
  → cover_letter             (Agent 3)
  → validation               (Agent 4)
  → route_after_validation ──┬─→ "correct"  → resume_tailor  (cycle)
                             └─→ "output"   → END
```

Agents 2 and 3 run sequentially rather than in parallel, and 3 runs after 2 deliberately: spec 03's
letter node reads `tailored_resume_json` so the two documents tell one story.

The correction edge re-enters at `resume_tailor`, which means a cover-letter-only failure also
re-runs the tailor. That is accepted, and it is cheap because of spec 03's correction mode: with no
`[SECTION:experience…]` errors outstanding, every resume section is carried forward unchanged and
the tailor makes zero LLM calls. **This property is a hard requirement on the correction path, not
an optimization** — without it, a letter fix would needlessly regenerate the entire resume and risk
introducing a new resume defect while fixing a letter one. Verified explicitly in acceptance.

### `route_after_validation(state) -> str`

The system's only branch point. Exactly two outcomes:

```python
def route_after_validation(state):
    if not state.validation_errors:
        return "output"          # clean
    if state.loop_count >= MAX_CORRECTION_LOOPS:   # 3, from .env
        return "output"          # bound reached — emit with errors surfaced
    return "correct"
```

Read in the runbook's own order — clean *or* bound-reached goes to output; only outstanding errors
under the bound cycle back. Note what the second branch means: **the system emits a document that
failed validation.** That is the specified behavior and it is the right one — a candidate with an
imperfect draft and a printed list of exactly what is wrong is better served than a candidate with
nothing. Spec 06 owns making those residual errors impossible to miss.

`loop_count` is compared, never modified, here. The validator is its only writer (spec 02/04), so
the bound is auditable in one place: `grep -rn "loop_count" src/` should show one increment and one
comparison.

**Off-by-one, stated explicitly because it is the likeliest defect in this phase:** the validator
increments *before* the router reads. After the first validation pass `loop_count == 1`. The
sequence of allowed correction cycles is therefore 1 → 2 → 3 corrections, with the router sending to
output when it reads 3. Total generation passes: initial + 3 corrections = 4. Total validation
passes: 4. Acceptance asserts the exact call counts so this cannot be off by one silently.

### Compilation

`build_graph()` constructs a `StateGraph(GenerationState)`, adds the four nodes under stable string
names, adds the linear edges, adds the conditional edge with its `{"correct": "resume_tailor",
"output": END}` mapping, sets the entry point, and returns `.compile()`. Module-level `graph =
build_graph()` for `main.py` to import.

Node names are the string keys used in edges and in LangGraph's stream events; keep them identical
to the function names so a trace is readable without a lookup table.

### Observability

The graph emits one line per node transition to stdout (`→ resume_tailor (loop 1)`), and on each
correction cycle prints the outstanding error count and the sections being re-run. Not a logging
framework — `print` — but present, because a 4-node cyclic graph against a local 27B model is
otherwise a silent multi-minute wait, and the first question on every failure is "which loop was it
on".

## 4 Implementation plan

1. Write `build_graph()` with the four nodes and the linear edges only, ending at `END` after
   validation. Confirm a single straight-through pass runs end to end and produces a populated final
   state.
2. Add `route_after_validation` and the conditional edge. Confirm the clean path exits.
3. Force the cycle: run against a JD deliberately mismatched to the master profile so B1's density
   check fails, and watch the loop run and (ideally) converge.
4. Force the bound: temporarily inject an unsatisfiable error to confirm the run terminates at
   exactly 3 corrections and exits via `"output"`, not by exhaustion or exception.
5. Assert the no-op correction property from the Topology section: a letter-only failure re-enters
   the tailor and produces zero tailor LLM calls.
6. Add the transition logging.

## 5 Acceptance criteria

- [x] `from src.graph import graph` imports and compiles with no error; the compiled graph's node
  set is exactly the four agents.
- [x] A clean run (JD well-matched to the master profile) reaches `END` with `loop_count == 1`,
  `validation_errors == []`, and both `tailored_resume_json` and `tailored_cover_letter` populated.
- [x] `route_after_validation` unit-tested directly on hand-built states — **with one owner-approved
  correction to the literal case list, see Live acceptance**: `([], 0) → "output"`,
  `(["e"], 0) → "correct"`, `(["e"], 2) → "correct"`, `(["e"], 3) → "correct"`,
  `(["e"], 4) → "output"`, `([], 3) → "output"`.
- [x] A forced-failure run terminates at exactly `loop_count == 4` (corrected from the spec's stated
  `3` — see Live acceptance) and exits via `"output"` — total validation-node invocations is 4
  (initial + 3 corrections), asserted by instrumented call count, not inferred from logs.
- [x] That bounded run still returns populated resume and letter fields, with the outstanding
  `validation_errors` intact in the final state (nothing cleared on the way out).
- [x] A cover-letter-only failure re-enters `resume_tailor` and makes **zero** tailor LLM calls,
  while `cover_letter` regenerates — asserted by per-node call counts.
- [x] A correction cycle demonstrably fixes something: an injected fake tool is caught, the cycle
  runs, the term is gone from the corrected resume, and validation passes clean on the next pass.
  The before/after bullet text is recorded in Live acceptance.
- [x] `grep -rn "loop_count" src/` shows exactly one increment (validation node) and one comparison
  (router); no other file mutates it.
- [x] `grep -rn "MAX_CORRECTION_LOOPS\|>= 3\|> 2" src/` shows the bound sourced from config in one
  place, not hardcoded at the comparison site.
- [x] The graph writes no files — `src/graph.py` contains no `open(`, no `docx`, no path writes;
  a full run leaves `output/` untouched.
- [x] `src/compiler.py` and `main.py` are still stubs.
- [x] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance (2026-07-30)

### Spec self-contradiction found and resolved (owner decision, 2026-07-30)

Spec 05's own router pseudocode (`if state.loop_count >= MAX_CORRECTION_LOOPS: return "output"`,
`MAX_CORRECTION_LOOPS=3`) and its own acceptance criteria are mutually inconsistent — no single
comparison satisfies both. Tracing the literal `>=` pseudocode with errors persisting forever:
validation call 1 → `loop_count=1` (correct) → call 2 → `loop_count=2` (correct) → call 3 →
`loop_count=3` (`3>=3`, **output**). That is **3 total validation calls**, not the 4 the acceptance
criteria explicitly claim ("total validation-node invocations is 4 (initial + 3 corrections)"), and
this same discrepancy makes the literal 5-case router unit-test list (which includes
`(["e"], 3) → "output"`) incompatible with the "4 total calls" claim too — both stem from the same
root inconsistency.

Presented to the owner with both readings spelled out; the owner chose to trust the "4 total calls"
narrative. `route_after_validation` therefore uses `state.loop_count > MAX_CORRECTION_LOOPS` (strictly
greater than), not `>=`. Consequence, confirmed live: a fully-exhausted run's final `loop_count` is
**4**, not the spec's stated `3` — the two acceptance-criteria bullets above are corrected
accordingly, and the router unit-test case `(["e"], 3)` now expects `"correct"` (with a new
`(["e"], 4) → "output"` case added) rather than the spec's literal `"output"`.

### 1. Compilation

`from src.graph import graph` compiles clean. `graph.get_graph().nodes.keys()` →
`{'__start__', 'keyword_extractor_node', 'resume_tailor_node', 'cover_letter_node',
'validation_node', '__end__'}` — exactly the four agents (using the full function names, including
the `_node` suffix, as the registered keys — a deliberate reading of "keep \[names\] identical to the
function names" over the topology diagram's shorthand labels).

### 2. Clean run (real LLM, real 5-entry profile, tightly-matched JD)

First two attempts (a JD mismatched to the profile's domain, and a lightly-matched AI-architect JD)
both converged to clean but needed one real correction each (genuine model behavior, not a bug — see
the "sections to re-run" trace in both logs). Third attempt, JD tightly matched to the candidate's
actual domain (multi-agent LLM platforms, RAG/pgvector, regulated-data compliance, Azure):
```
-> keyword_extractor_node (loop 0)
-> resume_tailor_node (loop 0)
-> cover_letter_node (loop 0)
-> validation_node (loop 0)
   0 outstanding errors
loop_count: 1
validation_errors: []
```
Both `tailored_resume_json` and `tailored_cover_letter` confirmed populated (summary begins "Senior
AI Architect with 8 years of production experience building automation and AI systems in regulated
industries including payments and healthca[re]...").

### 3. `route_after_validation` — 6 hand-built cases (5 from the spec + 1 added, see correction above)

All 6 pass: `([],0)→output`, `(["e"],0)→correct`, `(["e"],2)→correct`, `(["e"],3)→correct`,
`(["e"],4)→output`, `([],3)→output`.

### 4. Forced-bound termination (mocked validator, never converges)

Mocked `keyword_extractor_node`/`resume_tailor_node`/`cover_letter_node`/`validation_node` (pure
control-flow test — generation quality already proven live in specs 03/04) so validation always
returns exactly one error:
```
final loop_count: 4 (expect 4 -- initial pass + 3 corrections)
final validation_errors: ['[SECTION:summary] [LAYER:A1] fake error pass 4']
validation_node call count: 4
resume/letter populated: True True
```
Confirms termination at exactly 4 total validation calls, exit via `"output"`, and the outstanding
errors intact in the final state (not cleared on the way out).

### 5. Cover-letter-only failure — zero tailor LLM calls

Mocked validator returns exactly one `[SECTION:cover_letter]` error on pass 1, clean on pass 2. The
REAL (non-mocked) `resume_tailor_node` ran the correction pass with `get_llm` replaced by a function
that raises if called at all:
```
get_llm call count during the correction pass: 0 (expect 0)
resume_tailor_node call count: 2 (expect 2: initial + 1 correction)
cover_letter_node call count: 2 (expect 2)
final resume unchanged from seed: True
```

### 6. Real forced-cycle demonstration — injected fake tool, real correction, real re-validation

Started from the real clean state above; hand-injected a fabricated tool into one Example Consulting
Group bullet. *[Employer names and the firm's own size figures are replaced with the example
profile's; the injected term, both error strings, and the corrected text are otherwise as
observed.]*

**Before (injected):**
> "Architected the enterprise application suite for a $2B global firm, establishing C4 modeling as
> the firm-wide documentation standard with mandatory C1/C2 layers for all briefings, **leveraging
> Snowflake for the analytics warehouse.**"

**Real `validation_node` catches it — by BOTH A1 and A5:**
```
[SECTION:experience:2] [LAYER:A1] Tool/technology "Snowflake" not present in master profile...
[SECTION:experience:2] [LAYER:A5] Prohibited term "snowflake" used. Rule: No named data warehouse
platform experience. Closest adjacent work is the Example Payments ETL into pgvector and the HL7
interface work at Example Regional Hospital.
```

**Real `resume_tailor_node` correction pass — after:**
> "Served as enterprise architect across the full application suite at a $2B, 12,000+ person
> global firm; introduced C4 modeling, which the enterprise architecture team adopted as the
> firm-wide documentation standard with C1/C2 layers required in every briefing."

Snowflake confirmed absent from the corrected bullet. **Real `validation_node` on the corrected
resume: `validation_errors: []`.** The cycle demonstrably found and fixed a real problem.

### Static checks

- `grep -rn "loop_count" src/`: one increment (`nodes.py` — `validation_node`'s
  `state.loop_count + 1`), one comparison (`graph.py` — `route_after_validation`), all other hits are
  print statements, docstrings, or the `state.py` field declaration.
- `grep -rn "MAX_CORRECTION_LOOPS\|>= 3\|> 2" src/`: the bound is read from `.env` exactly once
  (`graph.py`'s module-level `MAX_CORRECTION_LOOPS = int(os.environ["MAX_CORRECTION_LOOPS"])`) and
  compared exactly once; no hardcoded magic number at the comparison site.
- `grep -n "open(\|docx" src/graph.py`: no matches. `output/llm-logs/*` timestamps checked against
  wall-clock — those are the standalone chat-model launcher's own process log (external to this
  repo's graph code), not anything `src/graph.py` wrote; the graph itself touches no files.
- `src/compiler.py` / `main.py` confirmed still spec-01 stub content, untouched.
- `node specs/lint.mjs` → `specs: 6 (done 5 · not-completed 1 · parked 0)` / `lint clean`.

Nothing else deferred. This spec is fully proven; no backfill-ledger entry needed beyond the
documented, owner-approved correction to the loop-bound comparison and its two dependent acceptance
numbers.
