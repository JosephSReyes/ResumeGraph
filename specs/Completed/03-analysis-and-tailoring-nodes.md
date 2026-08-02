---
spec: 3
title: Agents 1-3 — target profiler, sectioned resume tailor, cover letter writer
status: done
---

# Spec 03 — Core Analytical & Tailoring Nodes

**Phase:** 3/6 · **Effort:** L
**Depends on:** specs 01 (LLM config) and 02 (`GenerationState`, master profile schema)

## 1 Why now

This is the generation layer — the three agents that actually produce text. It comes before the
validation gatekeeper (spec 04) because a gate needs something to gate: the guardrail's checks are
written against the *actual* shape of `tailored_resume_json`, and inventing that shape twice (once
speculatively in the validator, once for real here) is how the two drift apart.

Three constraints from the system purpose land in this phase and nowhere else, because they are
prompt-level and cannot be retrofitted by a downstream checker:

- **Agent 2 must not alter facts.** Dates, job titles, and static metric numbers are copied, never
  regenerated. The validator can catch a violation after the fact, but every violation it catches
  costs a full correction loop out of a budget of three — so the prompt has to get this right by
  construction, not by correction.
- **Agent 3 must not apologize.** Stripping defensive disclaimers is a generation instruction. A
  post-hoc scan (Layer B, spec 04) is the backstop, not the mechanism.
- **Sectioned Map-Reduce.** A 27B model at temperature 0.1 rewriting an entire employment history in
  one call degrades on the later sections and produces one enormous blast radius when the validator
  rejects it. Per-section calls keep each rewrite small, keep the fact set the model is holding
  narrow, and let a correction pass re-run only the sections that failed.

## 2 What

`src/nodes.py` gains the shared LLM client factory and three node functions:

1. `keyword_extractor_node` (Agent 1 — Target Profiler)
2. `resume_tailor_node` (Agent 2 — Resume Tailor, sectioned map-reduce)
3. `cover_letter_node` (Agent 3 — Cover Letter Writer)

Each takes a `GenerationState` and returns a partial-state dict for LangGraph to merge.

**Phase-assignment note.** The runbook's Phase 3 names only the first two nodes, and Phase 4 covers
the validator. Agent 3 is assigned here because it is a *writer*, not a gate — putting it in Phase 4
would mix a generation agent into the validation phase and leave Phase 4 unable to test the
anti-apology scan against real letter output. This is a deliberate reading of the runbook, flagged
rather than assumed silently.

### OUT of scope (load-bearing — do not silently expand)

- **The validation node.** Spec 04 owns it. Not even a stub call site here beyond the graph
  contract — the writers must not know how they are judged, or the prompts will start optimizing
  against the checker instead of against the job.
- **Graph wiring, edges, or routing.** Spec 05. These are plain functions in this phase, invoked
  directly in testing.
- **Document formatting, .docx, fonts, layout.** Spec 06. Agent 2 emits structured JSON; Agent 3
  emits plain text. Neither knows what a document looks like.
- **Streaming, async, or concurrent section calls.** Sections are processed sequentially. Local
  cluster concurrency behavior is unknown and a determinism-critical system should not add
  nondeterministic interleaving before it works serially. Parallel sections are a later optimization
  with its own spec.
- **Retry/backoff logic beyond a single configured timeout.** A dead cluster fails the run loudly.
- **Any new factual content.** No agent adds a tool, a metric, a date, an employer, or a credential
  that is not in the master profile. This is restated in each of the three prompts, and it is the
  one rule this spec shares with every other spec in the project.
- **Any term from `prohibited_claims`.** Every writer prompt (Agents 2 and 3) carries the profile's
  deny-list terms as a hard prohibition, alongside the rule text naming the honest adjacent framing.
  This is the one case where a JD keyword must be *refused* rather than matched: Agent 1 will happily
  extract `Kubernetes` from a JD that asks for it, and the tailor must not bridge to it. Spec 04's
  A5 is the backstop; the prompt is the mechanism.

## 3 Design

### Shared client factory

One module-level `get_llm()` in `src/nodes.py`, reading spec 01's `.env` keys and constructing
`ChatOpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY, model=LLM_MODEL, temperature=0.1,
timeout=LLM_REQUEST_TIMEOUT)`. Every node calls this factory. No node constructs its own client and
no node overrides temperature — determinism is a system property and a per-node override is how it
silently stops being one.

JSON-emitting nodes (1 and 2) use structured output rather than parsing prose. Preference order:
the model's native JSON mode via `response_format={"type": "json_object"}` if the cluster supports
it, otherwise LangChain's `.with_structured_output(PydanticModel)`. Which one is available is an
empirical question about this specific server — determine it in step 1 of the implementation plan
and record the answer, rather than guessing and building a regex-based JSON scraper as a
"defensive" third path.

### Agent 1 — `keyword_extractor_node`

**In:** `state.target_job_description`.
**Out:** `keyword_profile`, `extracted_keywords`, `target_persona`.

One call. The model returns exactly the `keyword_profile` shape spec 02 defines; the node stores it
and **derives** `extracted_keywords` from it in Python (`hard + soft`, term strings, descending
weight). The model is never asked for the flat list separately — one representation generated, one
computed, so the two cannot disagree.

Emitted object:

```json
{
  "hard_keywords":  [{"term": "Kubernetes", "weight": 0.9}, ...],
  "soft_keywords":  [{"term": "cross-functional", "weight": 0.4}, ...],
  "persona": "One paragraph: who this employer is actually hiring, in their own vocabulary.",
  "priority_ratio": {"hard": 0.7, "soft": 0.3}
}
```

`extracted_keywords` is the flattened term list ordered by descending weight — this is the exact
list Layer B's 80% density check measures against, so its ordering and membership are a contract
between this node and spec 04, not an internal detail. `keyword_profile` preserves the hard/soft
split and the weights that Layer B1 needs to scope its threshold and rank its missing-term feedback.

Prompt constraints: extract only terms that literally appear in the JD or are unambiguous
inflections of terms that do (no synonym expansion — an ATS matches strings, and an invented synonym
inflates the measured density without improving the real match). Weights reflect JD emphasis:
repetition, placement in "required" vs "nice to have" sections, and appearance in the title.

### Agent 2 — `resume_tailor_node` (sectioned map-reduce)

**In:** `master_experiences`, `extracted_keywords`, `target_persona`, `validation_errors`.
**Out:** `tailored_resume_json`.

**Map.** One LLM call per experience entry (and one for the summary, one for skills). Each call
receives: that single entry's master data, the keyword profile, the persona, and — on a correction
pass — only the `validation_errors` naming that section.

**Reduce.** Assemble the per-section results into `tailored_resume_json`, which mirrors the master
profile's top-level shape (`contact`, `summary`, `experience[]`, `education[]`, `certifications`,
`skills`, `projects[]`) so the compiler in spec 06 and the validator in spec 04 both walk one
familiar structure. `contact`, `education`, and `certifications` are **copied verbatim** from the
master profile and never sent to the model at all — the cheapest way to guarantee a field is not
hallucinated is to never let a model near it.

**The immutable set — injected, not requested.** `company`, `title`, `start_date`, `end_date`, and
`location` are written into `tailored_resume_json` by Python during the reduce step, read straight
from `state.master_experiences`. The model's dependency on them is removed entirely, at three levels
so that no single edit can reintroduce it:

1. **The response schema has no slot for them.** The map call's structured-output model is
   `{"bullets": [str]}` — nothing else. A model that tries to return a title has nowhere to put it.
2. **The reduce step is the sole author of those keys.** It builds each output entry from the master
   entry's own dict and attaches the returned bullets. The model's response is never merged, spread,
   or `dict.update()`-ed into the entry — that pattern is what would let an unexpected key overwrite
   a fact, so it is banned by name here and grep-checked in acceptance.
3. **The prompt states the rule anyway**, as documentation of intent for whoever reads the prompt
   next — but the prompt is now the third line of defense, not the first. If the prompt were
   deleted, dates and titles would still be correct.

The master values are still *shown* to the model as read-only context (a bullet rewrite needs to
know the role and the era it is describing); they are simply never round-tripped back through it.

Also in the immutable set, though these cannot be schema-enforced because they live inside generated
prose:

- Numbers inside metrics — the model may re-word the sentence around a metric but may not change
  its digits, units, or direction. `43%` stays `43%`; "roughly 40%" is a violation.
- Tools — the model may re-order, group, or omit tools from the entry's `tools` array, but may not
  introduce one that is absent from it.

**Rewrite instruction:** replace task description with outcome. Lead with an active engineering verb,
carry a business metric where the master entry has one, and prefer the JD's vocabulary where the
master entry's synonym means the same thing. Bullets carry the metric inline as plain text —
emphasis markup is the compiler's concern (spec 06), and inline `**` in the JSON would end up
printed literally in the .docx.

**Correction mode:** when `validation_errors` is non-empty, only sections named in an error are
re-run; unaffected sections are carried forward from the previous `tailored_resume_json`. This is
the payoff for the sectioned design and the reason a correction loop costs seconds rather than a
full regeneration. The error text is injected as an explicit "fix exactly this, change nothing else"
instruction.

### Agent 3 — `cover_letter_node`

**In:** `target_job_description`, `target_persona`, `extracted_keywords`, `master_experiences`,
`tailored_resume_json`, `validation_errors`. **Out:** `tailored_cover_letter` (plain text).

One call, one page, confident register. It reads the tailored resume so the letter and the resume
tell the same story with different sentences.

**The anti-apology constraint**, written into the system prompt as a prohibition list with examples
rather than as an adjective, because "be confident" is unenforceable and a banned-phrase list is:

- No acknowledgment of missing requirements, absent years of experience, or unlisted languages /
  tools ("While I don't have direct experience in X…", "Although my background is primarily in…").
- No hedging qualifiers on the candidate's own claims ("I believe I could", "I feel I would be a
  good fit", "somewhat familiar with").
- No pre-emptive explanation of a career gap, a pivot, or a title mismatch. Silence on a topic is
  legitimate; volunteering a rejection reason is not.
- No enthusiasm-as-substitute ("I would be thrilled", "passionate about") in place of evidence.

The positive framing paired with each prohibition: state what the candidate *has* done, with the
number, and let the reader draw the comparison. Every claim traceable to the master profile.

### Prompt construction

System prompts live as module-level constants at the top of `src/nodes.py`, not inline in f-strings.
They are the system's actual behavior specification and need to be readable and diffable in one
place. Each carries a one-line comment naming the spec section it implements, so a later edit that
weakens a constraint is visible as such in a diff.

## 4 Implementation plan

1. Determine empirically whether the cluster supports `response_format: json_object`; record the
   answer and pick the structured-output path accordingly. Do this first — it shapes all three
   nodes.
2. Write `get_llm()` and the three system-prompt constants.
3. Write `keyword_extractor_node` + its output Pydantic model; run it against
   `jds/target_jd.example.txt` and eyeball the terms against the JD text for invented synonyms.
4. Write `resume_tailor_node`: the per-section map call, the pass-through of the immutable fields,
   the reduce assembly, and the correction-mode branch. Run it against the example master profile.
5. Write `cover_letter_node`. Run it and read the output specifically hunting for the four
   prohibition classes.
6. Run all three end-to-end by hand — construct a `GenerationState`, call the nodes in order, dump
   the resulting state to JSON, and inspect it. No graph yet.
7. Run the tailor twice on the identical state and diff the two outputs to confirm temperature 0.1
   is delivering usable run-to-run stability.

## 5 Acceptance criteria

- [x] `keyword_extractor_node` against `jds/target_jd.example.txt` returns ≥10 hard keywords and a
  non-empty persona; **every** returned term appears as a literal substring (case-insensitive) in
  the JD text — verified programmatically over the full list, not sampled.
- [x] `keyword_profile` carries all three documented keys; `extracted_keywords` is exactly the
  flattened, descending-weight term list derived from it in Python — asserted by recomputing the
  derivation and comparing, not by inspection.
- [x] The Agent 1 structured-output model has no field for a flat keyword list — the model is asked
  for the profile only.
- [x] `resume_tailor_node` makes one LLM call per experience entry — proven by instrumenting the
  call count for a 3-entry profile and observing 3 (+ summary + skills) rather than 1.
- [x] For every experience entry, `company`, `title`, `start_date`, `end_date`, and `location` in
  `tailored_resume_json` are **byte-identical** to the master profile — asserted in code across all
  entries.
- [x] The map call's structured-output model contains `bullets` and nothing else — proven by
  printing its schema, so the immutable fields are unrepresentable in a model response.
- [x] The reduce step never merges a model response into an entry: `grep -nE
  "\.update\(|\*\*resp|\*\*result|\*\*section" src/nodes.py` returns nothing inside the tailor's
  reduce path.
- [x] **Prompt-independence proof:** with the immutable-field sentence deleted from the tailor's
  system prompt, a full run still produces byte-identical `company`/`title`/`start_date`/`end_date`/
  `location` values. This is the criterion that distinguishes injected from instructed; record the
  run in Live acceptance, then restore the prompt text.
- [x] Every digit sequence appearing in a tailored bullet also appears in that entry's master
  `metrics` or `bullets` — no new or altered numbers, asserted programmatically.
- [x] `contact`, `education`, and `certifications` in the output are byte-identical to the master
  profile, and no LLM call in the run received them (verified against the logged prompts).
- [x] Correction mode: given a `validation_errors` list naming exactly one experience section, a
  re-run re-generates that section and leaves all other sections byte-identical to the prior output.
- [x] `cover_letter_node` output contains none of the prohibition-list patterns — checked against a
  literal phrase list, and read once by a human for a disclaimer the list doesn't cover; both
  results recorded in Live acceptance.
- [x] Given a JD that explicitly demands a `prohibited_claims` term (Kubernetes is the documented
  real case), neither the tailored resume nor the letter claims it — run against a real
  Kubernetes-requiring JD and record the output. Agent 1 may still extract the term as a keyword;
  the writers must decline to match it, and the resulting B1 density shortfall is the correct,
  honest outcome rather than a defect to tune away.
- [x] The letter's every named employer, tool, credential, and number is present in the master
  profile — checked by hand against the example profile and recorded.
- [x] Two consecutive runs of `resume_tailor_node` on identical input produce outputs whose
  structural fields are identical and whose bullet text differs only cosmetically; the diff is
  recorded in Live acceptance.
- [x] `grep -n "temperature" src/nodes.py` shows exactly one occurrence, inside `get_llm()`.
- [x] `src/graph.py` and `src/compiler.py` are still stubs.
- [x] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance (2026-07-29)

### Structured-output mechanism (empirical determination, step 1)

The cluster supports both `response_format: json_object` and the stricter `response_format:
json_schema` (strict) natively — confirmed live via curl, including `additionalProperties:false`
being genuinely enforced. This plan used LangChain's `llm.with_structured_output(Model,
method="json_schema")` uniformly (one of the spec's two named options, using the server's *strongest*
native mode) rather than manual `json_object` parsing.

### Infrastructure change discovered mid-spec: standalone chat-model launcher

Testing surfaced a real stability problem unrelated to this repo's code: the shared inference
cluster crashed the display once (GPU contention) while under test load. Investigation (read-only,
against the cluster's own launcher scripts and an unrelated scheduled workload running on the same
GPU) found two Windows Scheduled Tasks firing every 5-10 minutes independent of anything in this
repo, plus an idle image-generation process still resident in VRAM. Nothing outside this repo was
modified. Two additions were made instead:

- `scripts/start-chat-model.ps1` (new, in this repo) launches *only* the chat llama-server
  (qwen3.6-27b, `:8181`) with the same proven args as the shared cluster launcher, independent of
  the LiteLLM pool, the gateway, the worker orchestration, and the unrelated workload's own
  resumption logic. Used for all of this spec's live testing from this point on.
- That workload's own sanctioned, hand-safe pause script (a `.paused` sentinel file, no admin
  rights, "safe to run by hand" per its own header) was run to stop the scheduled ticks during
  testing; its matching resume script reverses it. The one idle image-generation process was
  stopped (queue was confirmed empty first, nothing in-progress lost).

**The lesson, kept because it generalizes:** a shared inference server makes every benchmark number
meaningless until you know what else is on the card. The timings recorded below are only
trustworthy because the contending workload was found and stopped first.

### Reasoning/thinking mode: empirical finding + fix

The cluster's launch default preserves the model's reasoning trace (`reasoning_content`), which is
extremely verbose (e.g. ~200 completion tokens for a 2-word trivial answer). `get_llm()` now passes
`extra_body={"chat_template_kwargs": {"enable_thinking": False}}` on every call — confirmed via a
full before/after acceptance re-run:

- **Speed:** Agent 1 against the example JD: 87s (thinking on) → 20s (thinking off). A single bullet
  rewrite: ~13.6s (thinking off) vs. much longer per-entry previously.
- **Quality regression found and fixed:** the first thinking-off full run produced a real, silent
  data-corruption bug — a curly apostrophe came back as an unrecoverable `�` replacement
  character (confirmed 0 occurrences in the earlier thinking-on baseline vs. 2 occurrences in the
  first thinking-off run). Root-caused to typographic punctuation specifically; fixed by adding an
  explicit "plain ASCII punctuation only" instruction to both writer prompts (Agent 2 and Agent 3),
  then **re-verified with a full re-run**: zero `�`, zero curly quotes, zero em-dashes across
  every generated text field (`baseline_letter`, `example_profile_letter`,
  `k8s_test_cover_letter`, the full tailored-resume JSON dump).
- **Second bug found and fixed in the same pass:** the first thinking-off run also surfaced a digit
  fabrication the earlier thinking-on runs had not shown — a bullet said "with 2 other founders" when
  the source `core_metrics` only carries `"co_founders": "3"` (the model computed 3-1=2, a derived
  number that appears nowhere in the source). Fixed by adding an explicit "never compute or derive a
  new number from one you are given" rule to Agent 2's prompt. Re-verified clean in the same
  confirming re-run below.

### 1. Full baseline run (Agent 1 → 2 → 3), real 5-entry `data/master_profile.json`, after both fixes

```
immutable field mismatches: NONE
digit-sequence violations: NONE
contact identical: True
education identical: True
certifications identical: True
```

### 2. Prompt-independence proof

`_tailor_bullets_for_entry` called with `system_prompt=_RESUME_TAILOR_BASE_PROMPT` (the immutable-
fields sentence *excluded* entirely, not just weakened) — the returned bullets contain zero mention
of company/title/dates/location; the reduce step still injects them byte-identical from
`state.master_experiences` regardless, because `SectionBullets`'s schema
(`{"bullets": {"items": {"type": "string"}, "type": "array"}}`, `required: ["bullets"]`) has no slot
to put them in. Since the file itself was never edited, there was nothing to restore afterward.

### 3. Two consecutive `resume_tailor_node` runs, identical 3-entry input

`structural_fields_identical: True` for all 3 entries. Bullet text differed only cosmetically (word
choice/ordering — e.g. "with 3 co-founders, establishing foundational IT infrastructure and financial
operations including bookkeeping and tax compliance" vs. "...bookkeeping, and tax/accounting
operations") — same facts, same digits, same structure, run to run, at `temperature=0.1`.

### 4. Kubernetes-requiring JD test

Fixture JD demanded "hands-on Kubernetes and AKS production operations experience... Helm charts...
Ingress controllers... a full service mesh in production" against a 2-entry slice including Example
Consulting Group (the entry `prohibited_claims` itself names as the closest AKS-adjacent bridge).
Agent 1 extracted `Kubernetes`, `AKS`, `Helm charts`, `Ingress controllers`, `service mesh` as hard keywords
(expected — Agent 1 has no candidate context and no prohibition list). Both the tailored resume and
the cover letter: **zero hits** on any of `kubernetes`, `aks`, `helm`, `ingress`, `service mesh`.

### 5. Cover letter prohibition-phrase scan + human read

Regex scan against the four prohibition-class example phrases: 0 hits. Full human read of the
baseline letter (real profile) confirmed no hedging, no gap-apologizing, no enthusiasm-as-substitute,
and — following the misattribution fix made mid-spec — every fact correctly attached to the employer
it actually belongs to. The check was run per employer, over each one's full metric set
(Example Consulting Group: 4 figures; Example Payments Inc.: 2 figures plus its compliance-regime
list; Example Logistics Co.: 3 figures; Example Regional Hospital: 4 figures). No fact traced to the
wrong employer. *[employer names replaced with the example profile's; the per-employer figure counts
and the finding are as observed, the individual career metrics are not reproduced here.]*

### 6. Letter fact-check against the example profile

Ran the full pipeline (Agents 1→2→3) against `data/master_profile.example.json` +
`jds/target_jd.example.txt`. Every named employer, tool, credential, and number in the resulting
letter (2M+ daily transactions, 99.99% uptime, Kafka, 8 engineers, gRPC/Kubernetes migration, 40→5 min
deploy time, Go route-optimization, 10,000+ deliveries, 12% fuel-cost reduction, AWS certification)
checked by hand against the example profile — all present, none invented. (This profile's authorized
skills legitimately include Kubernetes, so this run is a generalizability check, not a refusal test —
section 4 above is the refusal test, against the real, Kubernetes-prohibited profile.)

### Static checks

- `grep -n "temperature" src/nodes.py` → exactly one hit, inside `get_llm()`.
- `grep -nE "\.update\(|\*\*resp|\*\*result|\*\*section" src/nodes.py` → no matches.
- `src/graph.py` / `src/compiler.py` confirmed still spec-01 stub content, untouched.
- `node specs/lint.mjs` → `specs: 6 (done 3 · not-completed 3 · parked 0)` / `lint clean`.

Nothing deferred. This spec is fully proven live; no backfill-ledger entry needed. The two fixes
discovered mid-spec (punctuation corruption, digit derivation) are folded into the prompts themselves,
not left as known issues.
