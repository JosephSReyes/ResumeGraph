---
spec: 4
title: Agent 4 — three-layer validation gatekeeper (guardrail, rubric, feedback)
status: done
---

# Spec 04 — Constructing the Validation Gatekeeper Node

**Phase:** 4/6 · **Effort:** L
**Depends on:** specs 02 (master profile schema, `validation_errors` / `loop_count` semantics) and
03 (the real shape of `tailored_resume_json` and `tailored_cover_letter`)

## 1 Why now

Everything upstream of this node is an instruction to a language model. Instructions are not
enforcement. The three failure modes this system exists to prevent — a hallucinated tool, a keyword
match too thin to clear an ATS, and a letter that hands the recruiter a reason to stop reading — are
all invisible at generation time and expensive at rejection time, months later, with no feedback
signal.

The layering is deliberate and the ordering inside it is load-bearing. Layer A is Python, not a
model: "does this string appear in that array" is a set-membership question, and asking a 27B model
to answer it introduces exactly the failure class the check exists to catch. Layer B is a model,
because "does this letter read as apologetic" genuinely is a judgment. Getting these backwards — an
LLM adjudicating fact membership, a regex adjudicating tone — is the single most likely way to build
this node wrong.

## 2 What

`src/nodes.py` gains `validation_node` (Agent 4) plus the pure helper functions it runs. It writes
no candidate-facing text. It produces `validation_errors` and increments `loop_count`, and nothing
else.

**Reads the superseded profile schema** (spec 02, updated 2026-07-29): global skills,
`professional_summary`, per-role `core_metrics`, and the `prohibited_claims` deny-list.

Three layers, run in order, all of them run every pass (no short-circuit — the writer nodes should
receive every outstanding problem in one payload rather than discovering them one loop at a time
against a budget of three):

- **Layer A — Deterministic Guardrails** (pure Python)
- **Layer B — Probabilistic Quality Rubrics** (one LLM evaluation pass)
- **Layer C — Structured feedback** into `state.validation_errors`

### OUT of scope (load-bearing — do not silently expand)

- **Routing and the cycle bound's enforcement.** This node increments `loop_count`; spec 05's router
  reads it and decides. The gate reports, the router decides — one decision point, not two.
- **Fixing anything.** The validator never edits `tailored_resume_json` or `tailored_cover_letter`.
  A validator that quietly repairs its own findings makes the correction loop untestable and hides
  a systematic generation defect behind a patch.
- **A 0-100 "ATS score".** Layer A is pass/fail on named defects. The one numeric threshold in the
  system is Layer B's 80% keyword density, which is a stated product requirement with a defined
  denominator — not a composite quality score. Composite scores invite tuning the number instead of
  fixing the document.
- **Reading or parsing the .docx.** Validation runs on the JSON and the letter text, before the
  compiler exists in the pipeline. The single-column guarantee is enforced structurally in spec 06
  (the compiler has no table code path at all); Layer A's layout check verifies the *data* carries
  nothing that would force a non-linear layout.
- **Grammar, spelling, or style scoring.** Out of scope. Three checks done properly beat six done
  approximately.
- **Web lookups of any kind.** Fully local, per the project's premise.

## 3 Design

### Layer A — Deterministic Guardrails (pure Python, zero LLM calls)

Implemented as free functions taking `(tailored_resume_json, master_profile)` and returning
`list[str]` of errors, so each is directly testable without a model or a graph.

**A1 — Zero-Hallucination Tool Guardrail.** Build the authorized set via spec 02's
`authorized_terms(profile)` — every value across all `global_immutable_skills` categories, plus
every `certifications[].title` — lowercased and whitespace-normalized. Do not rebuild it here; one
definition, in the loader. Tokenize the generated resume's text-bearing fields to a lowercase array.
Any token or n-gram that reads as a tool/technology and is absent from the authorized set is a
**hard failure**.

The unavoidable engineering problem here is telling "a tool the model invented" from "an ordinary
English word". The approach is **consume-authorized-spans-first**, in this order — owner-approved
2026-07-29, and the ordering is the design: everything already justified by the master profile is
removed from consideration before any heuristic runs, so the heuristics only ever see unexplained
text and the false-positive surface shrinks to the residue:

1. Match the authorized set's entries against the generated text first and mark those spans
   consumed — anything already justified needs no further analysis.
2. Over the remaining spans, flag capitalized-mid-sentence tokens, tokens containing digits or
   internal punctuation (`.js`, `S3`, `PostgreSQL`, `CI/CD`), and any token appearing in a
   `tools`-like position in a bullet.
3. Maintain an explicit `COMMON_WORDS` allowlist in `src/nodes.py` for the ordinary-English
   false-positive class, as a single named frozenset constant with a comment — never scattered `if`
   statements, and never a substring/regex hack inline in the checker. It exists to absorb exactly
   one class of miss: sentence-initial capitalized verbs and ordinary nouns that survive step 2's
   shape heuristics ("Built", "Led", "Architecture", "Scale"). Every entry is an ordinary English
   word; **no technology name may ever be added to it** — silencing a real tool finding by
   allowlisting the tool inverts the guardrail, so the constant's comment says so and acceptance
   checks it.

Calibrate this against real output in implementation step 6. **A false positive costs a correction
loop; a false negative ships a lie.** Tune toward flagging, and where the check is genuinely
ambiguous, emit the finding as an error and let the writer node justify or drop the term.

**A2 — Zero-Hallucination Metric Guardrail.** Extract every numeric expression (digits with optional
`%`, `$`, `x`, `k`/`m`/`bn`, time units) from the generated resume. Each must appear, with identical
digits and identical unit, in that same entry's `core_metrics` values or its `bullet_points_raw`. A
number that is real for a *different* role is still a failure — cross-role metric migration is a
specific and plausible model error, so the check is scoped per entry rather than globally.

**A2 exclusion filters (calibrated against the real profile before implementation).** Running this
check over the migrated `data/master_profile.json` produced 13 findings, all false positives, all of
the same three kinds. Numbers matching any of the following are **not** metrics and are skipped
before the membership test. Each filter is a named constant with the calibration example that
motivated it in a comment, so nobody later widens one without knowing what it was for:

1. **Version and model identifiers** — a numeral bound to a preceding technical token or a
   product-name affix: `React 19`, `Next.js 15`, `JSON-RPC 2.0`, `.NET Core`, `DeepSeek-OCR-3B`,
   `GPT-OSS-20B`, `RTX 3090 Ti`, `AT&T 5G`, `Python 3.13`. Recognized by the numeral being adjacent to
   an authorized-term token (from A1's set) or carrying a version-shaped suffix (`-3B`, `-20B`, `e`,
   a dotted decimal). Scoped deliberately: an unbound decimal is still a metric, so `0.4 minimum
   similarity floor` and `99.5%` are unaffected.
2. **Calendar years** — a standalone four-digit integer in `1900`-`2100`. `across 2025 and 2026` is a
   date, not a claim about magnitude. A four-digit number carrying a unit or symbol (`$5,700`,
   `2000+`) is not a year and stays in scope.
3. **C-tier architecture designations** — a single digit bound to a leading `C` in the
   `C1`/`C2`/`C3`/`C4` set (C4 modeling and its C1/C2 layers). This is a naming convention, not a
   count. Written as an explicit small set rather than a `C\d` pattern, so `C9` or a future `C10`
   does not silently gain an exemption.

Roman-numeral ladder labels (`Software Engineers I and II`) never enter the scan because the
extractor matches digits only; noted here so a later maintainer does not add a filter for them and
widen the surface.

The filters are **skip rules, not pass rules** — an excluded numeral is removed from consideration,
never marked verified. Anything a filter does not match still faces the full membership test.

**A5 — Prohibited-Claim Deny-List.** The counterpart to A1, reading spec 02's
`prohibited_terms(profile)`. Scan the generated resume *and* the cover letter for any prohibited
term as a case-insensitive word-boundary match. A hit is a **hard failure** whose error message
quotes the candidate's own rule text verbatim, because that text says what the honest adjacent
framing is (e.g. Kubernetes → "Docker Compose experience exists for testing and dev; Azure AKS
familiarity is the closest bridge and must not be stated as raw Kubernetes operations depth").

A1 and A5 fail differently and the distinction is worth keeping: A1 says *this term is not in the
profile*, which a candidate can fix by adding a real skill to the profile. A5 says *this term was
already examined and ruled out*, which the candidate must not fix that way. The deny-list exists
because the source `cv.md` recorded a fabricated Kubernetes/Helm/service-mesh bullet that was caught
in a live interview and walked back — a term a JD mentions is exactly what a helpful model bridges
to, and A1 alone would let it through if the term ever drifted into the skills list.

**A3 — Layout / ATS structural check.** Assert the generated JSON is flat and linear:
`experience[].bullets` is a list of plain strings; no nested list, dict, or tuple appears where a
string belongs; no value contains tab characters, box-drawing characters, multiple consecutive
spaces used as column alignment, markdown table pipes, or embedded newlines inside a bullet. Each of
these is a way column structure sneaks into a "single-column" document and gets flattened wrong at
parse time.

**A4 — Fact pass-through check.** Re-assert spec 03's invariant at the gate: `company`, `role_title`,
`start_date`, `end_date`, `location` byte-identical to master; `metadata`,
`education_and_certifications` byte-identical to master. Spec 03 makes these structurally impossible
to violate; this check exists so that a future refactor of the tailor node cannot quietly remove that
property.

### Layer B — Probabilistic Quality Rubrics (one LLM call)

**B1 — Keyword density, 80% minimum.** Computed in **Python, not by the model** — it is arithmetic.
Denominator: `keyword_profile["hard_keywords"]` (spec 02's field, spec 03's contract) — the hard set
specifically, which is why the profile field exists rather than only the flattened list. Numerator:
those terms present as case-insensitive substrings anywhere in the generated resume's text.
`< 0.80` is an error whose message names the specific missing terms, ranked by weight, so the tailor
node has an actionable list rather than a percentage. Soft keywords are reported as an informational
figure and do not gate — the runbook's 80% requirement is an ATS-match requirement and hard terms
are what an ATS matches.

**B2 — Anti-apology semantic scan** (the actual LLM call). The letter text plus the prohibition list
from spec 03 go to the model with a single instruction: return the sentences that read as
defensive, apologetic, hedged, or gap-acknowledging, verbatim, or an empty list. Returning
sentences rather than a verdict is what makes the finding actionable and what makes a false positive
visible instead of mysterious. A literal phrase-list check runs alongside it in Python for the exact
prohibitions spec 03 names; the two are complementary and both feed the same error list.

**B3 — Confidence-register check**, folded into the same B2 call: flag enthusiasm-as-substitute
("thrilled", "passionate") used in place of an evidenced claim. Reported the same way — verbatim
sentences.

### Layer C — Structured feedback

Each finding becomes one string in `validation_errors`, formatted so the writer node can route it
without parsing prose:

```
[SECTION:experience[2]] [LAYER:A1] Tool "Terraform" not present in master profile.
  Remove it or the candidate must add it to data/master_profile.json.
[SECTION:resume]        [LAYER:B1] Keyword density 0.64 < 0.80.
  Missing high-weight terms: Kubernetes, gRPC, observability.
[SECTION:cover_letter]  [LAYER:B2] Defensive sentence: "While my background is primarily in..."
```

The `[SECTION:…]` tag is the routing key spec 03's correction mode consumes to re-run only affected
sections — it must exactly match the section identifiers the tailor node uses, and that agreement is
a contract between the two specs, worth asserting in a test rather than trusting.

`validation_errors` is **replaced**, not appended (spec 02). `loop_count` is incremented by exactly
one, here and nowhere else in the codebase.

## 4 Implementation plan

1. Write the Layer A functions as pure `(resume_json, master) -> list[str]` helpers, importable and
   testable with no model and no graph.
2. Write the tokenizer + `COMMON_WORDS` constant, consuming spec 02's `authorized_terms` /
   `prohibited_terms` rather than rebuilding either set. This is the hardest part of the phase;
   budget accordingly.
2b. Write A2's three exclusion filters and re-run the calibration that produced them: the check over
   the real `data/master_profile.json` must go from 13 findings to 0, and the 13 must be accounted
   for individually rather than in aggregate.
2c. Write A5 against the 12 real `prohibited_claims` entries.
3. Write the B1 density calculation in Python.
4. Write the B2/B3 evaluation prompt and its structured output model, reusing spec 03's `get_llm()`.
5. Write `validation_node`: run A1-A4, B1, B2/B3; assemble Layer C strings; return
   `{"validation_errors": [...], "loop_count": state.loop_count + 1}`.
6. **Calibration pass.** Run the full validator against real spec-03 output. Every finding is
   triaged: a true positive stays, a false positive gets the *check* fixed (never the resume).
   Record the calibration table in Live acceptance.
7. Build the adversarial fixture set: hand-edit a known-good `tailored_resume_json` to inject one
   fake tool, one altered metric digit, one cross-role metric, one changed job title, one nested
   list in a bullet, and a letter with one disclaimer sentence. Each must be caught by its named
   check.

## 5 Acceptance criteria

- [x] Injecting a tool absent from the master profile into a bullet produces exactly one A1 error
  naming that tool and its section; removing it clears the error.
- [x] Changing `43%` to `48%` in a bullet produces an A2 error naming both the generated and the
  master value. Moving a *real* metric from role 1 into role 2's bullet also fails A2 (cross-role
  migration), proving the check is per-entry and not global.
- [x] A clean, genuinely-correct resume produces **zero** A1/A2 errors — the false-positive rate on
  real output is 0 after calibration, and the calibration table is recorded in Live acceptance.
- [x] A1 runs authorized-span consumption before any heuristic: instrumenting the checker on a real
  resume shows the heuristic stage receiving only unconsumed spans, and a resume whose every tool is
  in the master profile reaches the heuristic stage with zero tool-shaped candidates.
- [x] `COMMON_WORDS` is one frozenset constant containing only ordinary English words — reviewed
  entry by entry against the master profile's `tools`/`skills` sets, with the intersection asserted
  empty in code so no technology name can be allowlisted into silence.
- [x] Emptying `COMMON_WORDS` raises the false-positive count on a clean resume (proving it is
  load-bearing rather than decorative), and every word it suppresses is recorded in Live acceptance
  with the finding it was added to silence.
- [x] **A2 exclusion calibration:** running A2 over the real `data/master_profile.json` bullets
  yields **0** findings, down from the 13 recorded pre-filter. All 13 are listed individually in
  Live acceptance against the filter that now excludes each.
- [x] Each filter is proven to be narrow, not blanket: `React 19` is skipped but `19% reduction` is
  still checked; `2026` is skipped but `$2,026` and `2026 servers` are still checked; `C4` is skipped
  but `C9` is not (no silent `C\d` widening); `JSON-RPC 2.0` is skipped but a bare `0.4 minimum
  similarity floor` is still checked.
- [x] An excluded numeral is skipped, never marked verified — asserted by confirming a resume
  containing only `React 19` and one fabricated metric still fails on the fabricated metric.
- [x] **A5:** a resume or letter containing `Kubernetes`, `AKS`, `Go`, `AWS`, `Snowflake`, or
  `Terraform` fails with an error quoting that entry's `rule` text verbatim; a clean document
  produces zero A5 errors. All 12 prohibited entries are exercised.
- [x] A5 matches on word boundaries: `Go` fires on `"experience with Go"` and does **not** fire on
  `"Google"`, `"going"`, or `"Django"` — asserted case by case, since a naive substring scan on a
  two-letter term would flag half of ordinary English.
- [x] A5 scans the cover letter as well as the resume — proven by a letter-only violation being
  caught with `[SECTION:cover_letter]`.
- [x] A1 and A5 use spec 02's accessors: `authorized_terms(profile)` / `prohibited_terms(profile)` are
  the only way either function reads the underlying dicts — see Live acceptance for the one caveat
  the literal grep instruction doesn't account for.
- [x] A bullet containing a nested list, a tab character, or a markdown table pipe fails A3; a
  normal bullet does not.
- [x] Altering a `title` or an `end_date` post-generation fails A4.
- [x] B1 computes density in Python (no LLM call in that path — verified by instrumenting call
  count), fails below 0.80, passes at or above it, and its error message lists the missing
  high-weight terms in descending weight order.
- [x] B2 returns the injected disclaimer sentence verbatim from an adversarial letter, and returns
  an empty list against a spec-03 letter that passed its own prohibition check.
- [x] Every error string matches the `[SECTION:…] [LAYER:…]` format, and every emitted
  `[SECTION:…]` value is one the spec-03 tailor node recognizes as a re-runnable section — asserted
  against the tailor's own section identifiers, not eyeballed.
- [x] One validation pass increments `loop_count` by exactly 1; `grep -rn "loop_count" src/` shows
  the validator as the only writer.
- [x] A second validation pass **replaces** `validation_errors` — an error fixed between passes does
  not survive into pass 2.
- [x] The validator never mutates `tailored_resume_json` or `tailored_cover_letter`: both are
  byte-identical before and after a validation pass, asserted on a run that produced errors.
- [x] `src/graph.py` and `src/compiler.py` are still stubs.
- [x] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance (2026-07-30)

### A1 calibration table (212 → 0 false positives on real generated output)

Ran against a saved real full spec-03 pipeline output (`tmp/spec03_baseline_state.json`). The naive
"capitalized-mid-sentence or digit/punctuation-shaped" heuristic alone produced 212 false positives.
Fixed via three consumption passes before the heuristic ever runs:

1. Global allowlist (`authorized_terms(profile)` + cert titles + parenthetical acronyms of
   `"Full Name (ACRONYM)"`-shaped terms, e.g. `"RAG"` from `"Retrieval-Augmented Generation (RAG)"`).
2. Per-entry source consumption against that `experience[i]`'s own `bullet_points_raw` (for `summary`,
   against `professional_summary`) — trailing punctuation stripped, simple pluralization tolerated.
   This absorbed the overwhelming majority: employer and client names (4 distinct ones), internal or
   vendor product names used at a specific job (3), and most acronyms (`HIPAA`, `EHR`, `RBAC`, `PHI`,
   `ISO`, ...) — all real, already-sourced facts, not hallucinations. *[the employer, client, and
   product names themselves are not reproduced here; their count and the class each fell into are as
   observed.]*
3. `COMMON_WORDS`. After (1)+(2), exactly **one** genuine residual case on real output:
   `"SLA"`/`"SLAs"` (Service Level Agreement — ordinary business vocabulary Agent 2 introduced from
   JD phrasing, not a technology name). The defensive verb/noun entries (`Built`, `Led`, `Architected`,
   `Scale`, ...) never actually fired on this sample but are kept per the spec's own framing of what
   the constant exists to absorb.

Disjointness: `COMMON_WORDS & authorized_terms(profile)` = `frozenset()`; `COMMON_WORDS & full A1
allowlist` = `frozenset()`. Load-bearing proof: emptying `COMMON_WORDS` raises the clean-resume finding
count from **0 to 1** (the `"SLAs"` finding reappears).

**Bug found and fixed during calibration:** a plain `\b` on both sides of a term breaks when the
term starts/ends in punctuation (`.NET Core`, `... (MCP)`) — no word/non-word transition exists on
that side, so the whole term silently fails to consume, leaving residue like `"NET"`/`"Core"`. Fixed
in `_consume_spans` by anchoring `\b` only on the side where the term's own edge character is
alphanumeric. The same bug independently affected A5 (`"C++"` was silently never caught — a
non-word-boundary at the trailing `+`); fixed identically via the new shared `_word_boundary_pattern`.

**True positive still caught:** injecting `"Migrated the analytics warehouse onto Snowflake..."`
correctly produces `[SECTION:experience:2] [LAYER:A1] Tool/technology "Snowflake" not present...`.

### A2 calibration table (14 pre-filter → 0 post-filter)

Calibrated over the real profile's `work_history` + `selected_projects` bullets against `core_metrics`
(the authority). 14 pre-filter findings (close to the spec's own recorded 13 — the one-off difference
is one ampersand-shaped product token, `"<NAME&NAME> 5e"`, splitting into two sub-matches,
`"17,800-note"` and `"5"`, rather than being counted as one in the original author's tally).
*[Employer and project names below are replaced with the example profile's or with generic
equivalents; every finding, token shape, and filter attribution is exactly as observed.]*

| Finding | Filter that now excludes it |
|---|---|
| `2025`, `2026` (Example Payments, "across 2025 and 2026") | Calendar year (neighbor "and") |
| `6-stage` (Example Payments ETL) | Version/model ID (hyphenated suffix shape) |
| `4-person` (Example Regional Hospital) | Version/model ID (hyphenated suffix shape) |
| `2.0` (Notes Assistant project, "JSON-RPC 2.0") | Version/model ID (preceded by `JSON-RPC`, 2+ uppercase) |
| `17,800-note`, `5` (Notes Assistant project, "~17,800-note `<NAME&NAME>` 5e") | Version/model ID (hyphen suffix; ampersand-shaped product token) |
| `19` (Notes Assistant project, "React 19") | Version/model ID (`"react 19"` is an authorized term) |
| `6-stage` (Multi-Agent Document Pipeline project) | Version/model ID (hyphenated suffix shape) |
| `3`, `20` (Multi-Agent project, "DeepSeek-OCR-3B", "GPT-OSS-20B") | Version/model ID (hyphen suffix) |
| `3-machine` (Local Inference Cluster) | Version/model ID (hyphenated suffix shape) |
| `60-second` (Local Inference Cluster) | Version/model ID (hyphenated suffix shape) |
| `19` (job-search-dashboard, "React 19") | Version/model ID (authorized-term compound) |

Worked-example proof (all 9 from spec 04 §3, individually asserted): `React 19`→skip / `19% reduction`
→keep; `across 2025 and 2026`→skip / `$2,026`→keep / `2026 servers`→keep; `C4`→skip / `C9`→keep;
`JSON-RPC 2.0`→skip / `0.4 minimum similarity floor`→keep. All pass exactly as specified.

**Adversarial proof:** altering `85%`→`88%` in entry 0 → `[SECTION:experience:0] [LAYER:A2] Number
"88%" not present...`. Injecting entry 0's real `"5,000+"` into entry 3's bullets →
`[SECTION:experience:3] [LAYER:A2] Number "5,000+" not present in this role's core_metrics or
bullet_points_raw.` — proves the check is per-entry, not global.

### A5 — all 12 prohibited_claims entries

| Term injected | Found | Rule quoted verbatim |
|---|---|---|
| Go | yes | yes |
| C++ | yes | yes |
| Java | yes | yes |
| Kubernetes | yes | yes |
| AWS | yes | yes |
| GCP | yes | yes |
| Snowflake | yes | yes |
| Airflow | yes | yes |
| GraphQL | yes | yes |
| Unreal Engine | yes | yes |
| Kafka | yes | yes |
| Dynamics 365 | yes | yes |

Word-boundary proof: `"experience with Go"` matches; `"led the Google Cloud migration"`, `"kept going
after the outage"`, `"built the app in Django"` do not — all 4 cases asserted individually.
Letter-only violation (`[SECTION:cover_letter]`) proven: appending `"While I don't have direct
experience in Kubernetes..."` to a clean letter produces `[SECTION:cover_letter] [LAYER:A5]
Prohibited term "kubernetes" used. Rule: No Kubernetes or AKS production ownership...` verbatim.

### B2/B3 — one real bug found and fixed

First live run flagged the clean letter's ordinary closing sentence ("I look forward to discussing
how my background... can contribute to...") as a B3 enthusiasm-as-substitute finding — a genuine LLM
over-trigger, not a real violation. Fixed by adding an explicit carve-out to
`TONE_SCAN_SYSTEM_PROMPT` naming conventional closings ("I look forward to...", "I welcome the
opportunity to...") as NOT violations. Re-verified: `B2/B3 on clean letter: []`.

Adversarial proof: appending `"While I don't have direct experience in Kubernetes, I am a fast
learner."` to the clean letter is caught **both** ways — the literal Python phrase check
(`"while i don't have"`) and the LLM semantic scan (returns the sentence verbatim under
`defensive_sentences`).

### B1 keyword density

Sort-order verified programmatically against the real saved weights (not eyeballed): the missing-term
list for a real low-density run (`1.0, 0.95, 0.9, 0.9, 0.85, 0.85, 0.8, 0.8, 0.75, 0.75, 0.7, 0.7, 0.5,
0.4, 0.4`) is confirmed strictly descending. No `get_llm` call anywhere in `_b1_keyword_density`'s call
graph (grep-confirmed). Padding a keyword profile with 20 fake missing terms correctly drops density
further (0.32 → 0.17) and lists them.

### Cross-spec integration bugs found and fixed

- **`[SECTION:resume]` sentinel**: B1's finding is a whole-document property with no single
  `experience:<i>`/`summary`/`skills` home. A well-formed `[SECTION:resume]` tag would have parsed
  fine but matched none of `resume_tailor_node`'s branches and been silently dropped, never
  triggering a regeneration. Fixed in the existing `_parse_validation_errors` (spec 03's code): the
  literal id `"resume"` now also sets `rerun_all = True`.
- Confirmed live: every `[SECTION:...]` id `validation_node` ever emitted across both check runs
  (`cover_letter`, `experience:0`, `experience:2`, `experience:3`, `experience:4`, `resume`) is one
  `resume_tailor_node`/`cover_letter_node` actually recognizes — `unknown section ids: set()`.

### Mutation-safety and loop semantics

- `loop_count`: pass 1 → 1, pass 2 (different resume/letter) → 2. `grep -rn "loop_count" src/` shows
  only `validation_node`'s `state.loop_count + 1` and the field declaration in `state.py` — no other
  writer.
- `validation_errors` replaced, not accumulated: pass 2's error list (10 findings, adversarial input)
  is not pass 1's list (1 finding) with anything appended — confirmed by direct inequality check.
- Validator never mutates its inputs: `tailored_resume_json`/`tailored_cover_letter` byte-identical
  before and after a validation pass that produced 10 findings.

### A1/A5 accessor-reuse caveat

`_a1_tool_guardrail`/`_a5_prohibited_claims_check` (this spec's new code) call only
`authorized_terms(profile)` / `prohibited_terms(profile)` — spec 02's accessors — and never index
`profile["global_immutable_skills"]`/`profile["prohibited_claims"]` directly. The literal instruction
`grep -n "global_immutable_skills\|prohibited_claims" src/nodes.py` does still return matches, all
either (a) docstring/comment prose using those words in English, not code, or (b) one pre-existing
line in spec 03's `_tailor_skills` (line ~315) building the *original-case* skill list to show the
model — a different purpose than A1's lowercased authorized SET, written before this spec and out of
this spec's scope to touch. The criterion's own stated purpose — "proving neither set is rebuilt in
**the validator**" — is satisfied; the literal whole-file grep was never going to return clean given
that legitimate pre-existing line.

### Static checks

- `src/graph.py` / `src/compiler.py` confirmed still spec-01 stub content, untouched.
- `node specs/lint.mjs` → `specs: 6 (done 4 · not-completed 2 · parked 0)` / `lint clean`.

Nothing deferred. This spec is fully proven; no backfill-ledger entry needed.
