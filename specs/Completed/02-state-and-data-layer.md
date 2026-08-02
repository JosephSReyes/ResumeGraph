---
spec: 2
title: GenerationState Pydantic model and the immutable master profile schema
status: done
---

# Spec 02 — Structural Data Layers & State Management

**Phase:** 2/6 · **Effort:** S
**Depends on:** spec 01 (venv, package skeleton, config keys)

## 1 Why now

Every later phase reads and writes one shared object. If its shape is discovered incrementally —
node by node — the graph ends up with fields that only one node understands, optional-everything
typing, and a correction loop that cannot tell "not yet produced" from "produced and empty". That
distinction is load-bearing here: the router in spec 05 branches on whether `validation_errors` is
empty, and the tailor node in spec 03 branches on whether it is being called for the first time or
as a correction pass.

The master profile schema has the same urgency for a different reason. It is the sole factual
authority for the Zero-Hallucination Guardrail in spec 04 — the guardrail is a set-membership test
against this file, so a field the guardrail needs but the file does not carry becomes an unfixable
false positive later. Defining the schema before any generation code exists is what makes the
guardrail a mechanical check rather than a judgment call.

## 2 What

1. `src/state.py` — a `GenerationState` Pydantic model carrying the eight fields the runbook names,
   with the types, defaults, and mutation semantics LangGraph needs.
2. A documented, validated schema for `data/master_profile.json`, plus a loader that fails loudly on
   a malformed profile rather than letting a typo become a hallucination finding in Phase 4.
3. A populated `data/master_profile.example.json` conforming to that schema, extending spec 01's
   minimal placeholder.

### OUT of scope (load-bearing — do not silently expand)

- **Any node logic, prompt, or LLM call.** This phase produces data structures only.
- **A database, ORM, or persistence layer.** The master profile is a JSON file read once per run.
  Runs are not persisted; there is no history, no cache, and no run ID.
- **LangGraph checkpointers / thread persistence.** The graph runs to completion in one process
  invocation. If resumability is ever wanted it is its own spec.
- **Editing or normalizing the master profile programmatically.** The profile is *immutable factual
  master data* — the system reads it and never writes it. No auto-fill, no dedupe, no "helpfully
  adding" a tool it saw in the resume. That inversion would defeat the entire guardrail.
- **Inferring the schema from the candidate's existing resume.** The schema is defined here
  deliberately; populating it with real data is a manual step the candidate does.

## 3 Design

### `GenerationState`

A Pydantic `BaseModel` with the eight runbook fields plus `keyword_profile` (owner-approved
2026-07-29; see **Keyword weighting** below):

| Field | Type | Default | Written by | Read by |
|---|---|---|---|---|
| `target_job_description` | `str` | `""` | `main.py` (spec 06) | Agents 1, 3 |
| `master_experiences` | `dict` | `{}` | `main.py` | Agent 2, validation |
| `extracted_keywords` | `list[str]` | `[]` | Agent 1 | Agents 2, 3, Layer B |
| `keyword_profile` | `dict` | `{}` | Agent 1 | Agents 2, 3, Layer B1 |
| `target_persona` | `str` | `""` | Agent 1 | Agents 2, 3 |
| `tailored_resume_json` | `dict` | `{}` | Agent 2 | validation, compiler |
| `tailored_cover_letter` | `str` | `""` | Agent 3 | validation, compiler |
| `validation_errors` | `list[str]` | `[]` | Agent 4 | router, Agents 2 & 3 |
| `loop_count` | `int` | `0` | Agent 4 | router |

Defaults are non-`None` empty values throughout. `None` would force every consumer to write a
two-branch guard, and "empty list" already carries the meaning the router needs.

**Keyword weighting (resolved).** Agent 1 must emit hard keywords, soft keywords, *and* relative
weighting ratios. Those three outputs live in `keyword_profile`, a ninth field added beyond the
runbook's list, because the alternative — ordering `extracted_keywords` by weight and then
discarding the weights — makes the ratio Agent 1 is required to produce unusable by every downstream
consumer of it.

The division of labor between the two keyword fields is a contract, not a stylistic choice:

- `extracted_keywords: list[str]` stays exactly as the runbook types it — the **flat, weight-ordered
  ATS-matching surface**. It is what Layer B1's 80% density check measures against and what the
  tailor prompt receives as its vocabulary target. Nothing downstream needs to understand a dict to
  do keyword matching.
- `keyword_profile: dict` carries the **structure behind that list**:

  ```python
  {
    "hard_keywords": [{"term": "Kubernetes", "weight": 0.9}, ...],
    "soft_keywords": [{"term": "cross-functional", "weight": 0.4}, ...],
    "priority_ratio": {"hard": 0.7, "soft": 0.3},
  }
  ```

  Three consumers need it and none of them can work from the flat list: Layer B1 needs the
  hard/soft split (its 80% threshold is measured over hard terms only — see spec 04) and the weights
  (its error message ranks missing terms by weight so the tailor fixes the expensive gaps first);
  Agent 2 needs `priority_ratio` to decide how much of a bullet's limited space goes to technical
  vocabulary versus domain language; Agent 3 needs the same for the letter's register.

`extracted_keywords` is **derived** from `keyword_profile`, not independently generated —
`hard_keywords + soft_keywords`, flattened to terms, sorted by descending weight. Deriving it in
Python rather than asking the model for both representations is what keeps the two from disagreeing.
Agent 1 returns one object; the node computes the list.

**Mutation semantics.** LangGraph merges each node's returned partial state into the running state.
Two fields need explicit reducer behavior rather than last-write-wins:

- `validation_errors` — **replaced** on each validation pass, not appended across passes. Errors
  from loop 1 that were fixed must not persist into loop 2's feedback, or the writer nodes get told
  to fix things they already fixed. The correction *history* is not needed; only the current
  outstanding set is.
- `loop_count` — incremented by the validation node only, exactly once per validation pass. No other
  node touches it. This single-writer rule is what makes the max-3 bound in spec 05 auditable.

Both rules are stated as docstring comments on the fields, because they are the two places a later
edit would silently break the loop bound.

### Master profile schema

**Superseded 2026-07-29.** The schema below replaces the earlier `contact`/`experience[]`-with-
per-role-`tools` sketch. The real `data/master_profile.json` was migrated from the legacy `cv.md` in
this shape and is the authority; the spec follows the file, not the reverse.

`data/master_profile.json`:

```json
{
  "metadata": { "name", "email", "phone", "location", "linkedin", "github" },
  "professional_summary": "...",
  "global_immutable_skills": { "<category>": ["..."] },
  "work_history": [
    {
      "company": "...",
      "role_title": "...",
      "location": "...",
      "start_date": "MMM YYYY",
      "end_date": "MMM YYYY | Present",
      "core_metrics": { "<metric_name>": "<value string>" },
      "bullet_points_raw": ["..."]
    }
  ],
  "selected_projects": [
    { "title", "context", "core_metrics": {...}, "bullet_points": ["..."] }
  ],
  "education_and_certifications": {
    "degrees": [{ "type", "major", "institution", "date",
                  "advanced_coursework"?, "honors"?, "gpa"? }],
    "certifications": [{ "title", "issuer", "date" }]
  },
  "prohibited_claims": [{ "term": "...", "rule": "...", "confirmed": true }]
}
```

**What changed and why it matters to Phase 4.**

- **Skills are global, not per-role.** `global_immutable_skills` is one categorized dict rather than
  a `tools` array on each entry. A1's authorized-tool set is therefore built once from every value in
  every category. The per-entry scoping the old sketch implied was never real anyway — a candidate's
  skills are a property of the candidate, not of one job.
- **`core_metrics` is per-role and stays that way.** A2's per-entry metric scoping (a real number
  from role 1 appearing in role 2's bullet is still a failure) survives intact, now keyed off
  `core_metrics` instead of a `metrics` array. **Every operational number appearing in a role's
  `bullet_points_raw` must also appear in that role's `core_metrics`** — the dict is the authority,
  the prose is the source. Verified over the real file: 13 apparent violations were all version
  identifiers and labels, which is what drove spec 04's exclusion filters.
- **`professional_summary`** is the summary section Agent 2 tailors. Its absence from the migration
  template was a gap; it is required here.
- **`prohibited_claims` is a deny-list**, and it is the highest-value field in the file. The
  allow-list (`global_immutable_skills`) catches a term the candidate does not have; the deny-list
  catches the specific terms he has already been burned by claiming. Each entry carries the term, the
  rule in the candidate's own words, and a `confirmed` flag. **Consumed by two phases:** Agent 2/3's
  prompts receive the term list as a hard prohibition (spec 03), and Layer A gets check **A5** for
  it (spec 04). This field exists because the migration source recorded a real fabricated-Kubernetes
  bullet that was caught and walked back; without it, nothing stops that class of claim returning.

**Date format.** `"MMM YYYY"` — three-letter English month, space, four-digit year (`Dec 2021`), or
the literal `Present` for `end_date` only. This is the format the real file carries, and it is a
human-readable format the compiler prints verbatim. The validator accepts exactly this and rejects
`2021-12`, `December 2021`, and bare `2021`. Deliberately not normalized to a `date` object:
these values are printed, never computed with, and a round-trip through `datetime` would only
introduce a chance of reformatting a fact.

**Immutability contract**, stated in the loader's docstring and enforced by having no write path:
the system reads this file and never modifies it. Adding a tool the candidate does not actually have
is the one failure mode this whole architecture is built to prevent; the profile is the only place a
new fact can enter, and only the candidate puts it there.

### Loader

`load_master_profile(path) -> dict` in `src/state.py`, returning the parsed dict for
`state.master_experiences`. It validates against a Pydantic `MasterProfile` model and raises on:
a missing required top-level key; a `work_history` entry missing `company`/`role_title`/
`start_date`/`end_date`; a date not matching `MMM YYYY` (or `Present` in `end_date`); an absent
`core_metrics` or `bullet_points_raw` key (**empty is legal** — a role genuinely may have no
headline metric; absent means the author forgot the key); or a `prohibited_claims` entry missing
`term` or `rule`.

Returning a plain `dict` rather than the model keeps `master_experiences: dict` honest per the
runbook while still getting validation at the boundary.

Two convenience accessors live beside it, because three downstream consumers would otherwise each
reimplement them and drift:

- `authorized_terms(profile) -> set[str]` — every value in every `global_immutable_skills` category,
  lowercased and whitespace-normalized. A1's allow-list.
- `prohibited_terms(profile) -> dict[str, str]` — `{lowercased term: rule}`, with slash-separated
  entries (`"Snowflake / BigQuery / Redshift"`, `"Kafka / CQRS / DDD / Terraform / Ansible"`) split
  into their individual terms so a substring scan can match one of them. A5's deny-list.

## 4 Implementation plan

1. Write `src/state.py`: `GenerationState` (nine fields), the two mutation-semantics docstrings,
   `MasterProfile` (+ nested `WorkHistoryEntry`, `ProjectEntry`, `Degree`, `Certification`,
   `ProhibitedClaim`), `load_master_profile`, `authorized_terms`, and `prohibited_terms`.
2. Validate against the **real** `data/master_profile.json` (already migrated from `cv.md`, 5 roles /
   6 projects / 12 prohibited claims / 142 skills across 9 categories) — this file is the fixture,
   so the schema is checked against real data rather than a hand-built happy path.
3. Derive `data/master_profile.example.json` from the real file by redaction: same shape, two
   work-history entries (one with `end_date: "Present"`), one project, two prohibited claims,
   placeholder contact values. It must pass the same loader.
4. Write a throwaway check exercising the loader against both files and against four deliberately
   broken copies (missing `role_title`; `start_date: "2021-12"`; absent `core_metrics` key;
   `prohibited_claims` entry missing `rule`); record the error messages in Live acceptance.
5. Confirm `GenerationState()` constructs with zero arguments and every field holds its documented
   empty default.

## 5 Acceptance criteria

- [x] `GenerationState()` constructs with no arguments; all **nine** fields — the eight runbook
  fields plus `keyword_profile` — exist with the documented non-`None` empty defaults, verified by
  printing `.model_dump()`.
- [x] `keyword_profile` accepts the documented three-key shape
  (`hard_keywords` / `soft_keywords` / `priority_ratio`) and the field docstring states that
  `extracted_keywords` is derived from it in Python, never generated separately.
- [x] `GenerationState` rejects a wrong-typed assignment (e.g. `loop_count="3"` where a string is not
  coercible, `validation_errors="oops"`) with a Pydantic `ValidationError` — proven by an actual
  failing construction, not by inspection.
- [x] `load_master_profile("data/master_profile.json")` loads the **real** migrated profile clean and
  returns a dict with 5 `work_history` entries, 6 `selected_projects`, 12 `prohibited_claims`, and 9
  `global_immutable_skills` categories; `data/master_profile.example.json` passes the same loader.
- [x] Every `work_history` entry carries non-absent `core_metrics` and `bullet_points_raw` keys, and
  `professional_summary` is a non-empty string.
- [x] The loader raises with a message naming the offending field on each of the four broken
  fixtures (missing `role_title`; `start_date: "2021-12"`; absent `core_metrics`; a
  `prohibited_claims` entry missing `rule`); the four messages are recorded verbatim in Live
  acceptance.
- [x] The date validator accepts `"Dec 2021"` and `"Present"` (in `end_date` only) and rejects
  `"2021-12"`, `"December 2021"`, `"2021"`, and `"Present"` in `start_date` — asserted case by case.
- [x] `authorized_terms(profile)` returns 142 lowercased terms drawn from all 9 categories;
  `prohibited_terms(profile)` returns a mapping that includes `"kubernetes"`, `"aks"`, `"snowflake"`,
  `"bigquery"`, and `"terraform"` as **separate** keys, proving slash-separated entries are split.
- [x] `authorized_terms` and `prohibited_terms` are disjoint — asserted in code. An overlap means the
  profile both allows and forbids a term, which is a data defect the loader must surface rather than
  let A1 and A5 disagree about at runtime.
- [x] `grep -rn "master_profile" src/` shows no write, `open(..., "w")`, or `json.dump` against the
  profile path anywhere in the package.
- [x] The field docstrings state the two mutation rules explicitly: `validation_errors` is replaced
  per pass (not accumulated), `loop_count` is written only by the validation node.
- [x] `src/nodes.py`, `src/graph.py`, and `src/compiler.py` are still spec-01 stubs — this phase
  touched neither.
- [x] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance (2026-07-29)

All checks below are offline (no live/external system involved — this phase is pure data
structures) and were run for real, not just asserted in code, via a throwaway script deleted after
use (per the spec's own wording).

**1. `GenerationState()` zero-arg construction** — `.model_dump()`:
```
{'target_job_description': '', 'master_experiences': {}, 'extracted_keywords': [], 'keyword_profile': {}, 'target_persona': '', 'tailored_resume_json': {}, 'tailored_cover_letter': '', 'validation_errors': [], 'loop_count': 0}
```

**2. Wrong-typed assignment rejected** (`GenerationState` uses `model_config = ConfigDict(strict=True)`
so a numeric string is not silently coerced):
```
loop_count='3' raised ValidationError:
1 validation error for GenerationState
loop_count
  Input should be a valid integer [type=int_type, input_value='3', input_type=str]

validation_errors='oops' raised ValidationError:
1 validation error for GenerationState
validation_errors
  Input should be a valid list [type=list_type, input_value='oops', input_type=str]
```

**3. Real profile (`data/master_profile.json`) loads clean:**
```
work_history: 5
selected_projects: 6
prohibited_claims: 12
skill categories: 9
```
`data/master_profile.example.json` also loaded clean through the same `load_master_profile` (no
changes were needed — spec 01 already wrote it to this finalized shape).

**4. Broken-fixture error messages (verbatim), each naming the offending field:**
```
--- missing role_title ---
1 validation error for MasterProfile
work_history.0.role_title
  Field required [type=missing, ...]

--- start_date: '2021-12' ---
1 validation error for MasterProfile
work_history.0.start_date
  Value error, work_history.start_date must be 'MMM YYYY' (e.g. 'Dec 2021'), got '2021-12' [type=value_error, ...]

--- absent core_metrics ---
1 validation error for MasterProfile
work_history.0.core_metrics
  Field required [type=missing, ...]

--- prohibited_claims missing rule ---
1 validation error for MasterProfile
prohibited_claims.0.rule
  Field required [type=missing, ...]
```

**5. Date validator accept/reject, asserted case by case (all 10 cases PASS):**
`start_date`: `"Dec 2021"` accepted, `"Present"`/`"2021-12"`/`"December 2021"`/`"2021"` rejected.
`end_date`: `"Dec 2021"` and `"Present"` accepted, `"2021-12"`/`"December 2021"`/`"2021"` rejected.

**6. `authorized_terms` / `prohibited_terms`:**
```
authorized_terms count: 142
prohibited_terms keys: ['airflow', 'aks', 'ansible', 'aws', 'bigquery', 'c++', 'cqrs', 'ddd', 'dynamics 365', 'gcp', 'go', 'golang', 'graphql', 'java', 'kafka', 'kubernetes', 'luigi', 'power platform', 'redshift', 'snowflake', 'terraform', 'unreal engine']
'kubernetes' in prohibited_terms: True
'aks' in prohibited_terms: True
'snowflake' in prohibited_terms: True
'bigquery' in prohibited_terms: True
'terraform' in prohibited_terms: True
disjoint: True
```

**7. Static checks:**
- `grep -rn "master_profile" src/` — matches only the docstring/function-name references in
  `src/state.py` (plus a `__pycache__` binary match); no `open(..., "w")` or `json.dump` against the
  profile path anywhere.
- `src/nodes.py`, `src/graph.py`, `src/compiler.py` confirmed byte-identical to their spec-01
  stub content (single docstring, no imports/functions) — untouched.
- `node specs/lint.mjs` → `specs: 6 (done 1 · not-completed 5 · parked 0)` / `lint clean`.

Nothing deferred. This spec is fully proven; no backfill-ledger entry needed.
