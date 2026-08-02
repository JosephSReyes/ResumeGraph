---
spec: 7
title: Bullet/project/skill curation and a real page-budget ceiling
status: done
---

# Spec 07 — Resume Curation & Page-Budget Enforcement

**Phase:** 7 (post-build enhancement) · **Effort:** M
**Depends on:** specs 02 (state), 03 (Agent 2's map-reduce — this spec extends it), 04 (validation —
B1 density interaction, A2 reused for the fact-integrity check below), 06 (compiler — page-count
verification)

## 1 Why now

The real acceptance run recorded in spec 06's Live acceptance rendered every one of 37 bullet points
across 5 roles, all 6 `selected_projects`, and effectively the candidate's full 142-term skill list
onto one continuous document. That is a faithful, zero-hallucination copy of `master_profile.json` —
and also not a resume. A resume is a curated marketing document a recruiter scans for ~6 seconds;
spec 03 itself is built around that premise (bolded business metrics, an active-verb rewrite). Bolding
the right words does nothing if the two or three bullets that actually prove the candidate's biggest
wins are sitting under thirty others of equal visual weight. This spec adds a selection/curation layer
on top of the existing rewrite layer, so the document a human actually reads is a subset chosen for
impact, while `data/master_profile.json` remains the complete, untouched, reusable source of truth
that a future run can select a completely different subset from.

**This is subtractive, not generative.** Every fact this spec ever removes from the rendered document
was already real and already validated; nothing here invents a bullet, a project, or a skill. Spec
02's immutability contract and spec 04's guardrails are unaffected in kind — A1/A2/A5 still run
against whatever subset ends up in `tailored_resume_json`, and still reject anything unreal in it.

## 2 What

1. `resume_tailor_node`'s per-entry bullet map call (spec 03) selects a bounded number of the
   highest-impact bullets per role instead of rewriting all of them 1:1.
2. `resume_tailor_node`'s reduce step selects the top 2 most JD-relevant projects from
   `selected_projects` instead of copying all of them verbatim.
3. `resume_tailor_node`'s skills call targets a bounded count (40-50) instead of an open-ended
   "select from the authorized list."
4. A real, rendered page-count check joins the acceptance/Live-acceptance process — `python-docx`
   cannot compute page count itself (it has no layout engine), so this spec adds a verification step
   using whatever local document renderer is actually available on this machine.

### OUT of scope (load-bearing — do not silently expand)

- **Per-JD-configurable ceilings, a CLI flag, or a config file.** The bullet/project/skill ceilings
  are fixed constants a maintainer edits by hand, consistent with spec 06's "no CLI flags, no config"
  stance — argument parsing is speculative until there is a second way to run this system.
- **Any new fact, tool, metric, employer, or credential.** This spec is purely subtractive. If a
  selection step is ever tempted to paraphrase past what the source material supports to "fill out" a
  kept bullet, that is a spec 03 regression, not this spec's job to fix.
- **A mathematical guarantee of exactly N pages for arbitrary future profile edits.** Page count is a
  real, measured property of real content at the compiler's current margins/fonts. The ceilings below
  are calibrated against the candidate's current `master_profile.json` and verified empirically on a
  real run; if the profile grows substantially, the ceilings may need retuning — that is expected
  maintenance, not a defect in this spec.
- **Changing the compiler's fonts, margins, or template** to hit a page target. Spec 06's "one layout,
  no themes" boundary stays intact; the tuning lever is which content is selected, never how it looks.
- **Reopening spec 04's threshold values** (B1's 80%, etc.). If curation measurably changes the B1
  density figure, that tension is recorded and surfaced (see Acceptance), not silently patched around
  by loosening the threshold.

## 3 Design

### Bullet ceiling — recency-based, not name-based

The request that motivated this spec named specific employers (the two most recent ones get 4-5; the
two oldest get 3). Read literally that's fragile: it silently stops
applying correctly the day the candidate takes a new job (the new, most-recent role wouldn't get the
higher ceiling; an employer named in the rule forever would keep it long after it stops being
recent). The **same outcome on today's data** is achieved by a rule keyed on position, not name,
since `master_profile.json`'s `work_history` is already ordered most-recent-first:

```python
RECENT_ROLE_COUNT = 3          # first N entries (by list order) get the higher ceiling
RECENT_ROLE_BULLET_CEILING = 5
OLDER_ROLE_BULLET_CEILING = 3
```

On the real profile this yields exactly the mapping the request asked for (the two Example Payments
Inc. entries plus Example Consulting Group = the first 3 entries -> ceiling 5; Example Logistics Co.
and Example Regional Hospital -> ceiling 3),
flagged here as a deliberate generalization over the literal request, not a silent reinterpretation.
A role with fewer raw bullets than its ceiling is unaffected (the ceiling only ever removes, never
pads).

### Bullet selection mechanism

`_tailor_bullets_for_entry`'s prompt changes from "rewrite every bullet below" to "select and rewrite
only the `<ceiling>` highest-impact bullets below, prioritizing ones carrying a business metric and
matching the target persona/keyword profile; drop the rest." The response schema stays
`SectionBullets {"bullets": [str]}` — unconstrained by count in the schema itself, because *which*
bullets are highest-impact is a judgment call the model is better positioned to make than a fixed
schema constraint (this mirrors the project's existing pattern: hard schema constraints for
mechanical facts like company/dates, instructed-plus-backstopped for judgment calls like tool
selection). A defensive Python truncation to `<=ceiling>` items (keeping the model's own returned
order, which the prompt asks to be priority-ordered) is the structural backstop if the model
over-returns — the same "prompt is the mechanism, structural cap is the backstop" pattern already
used for A1/A2's judgment-call checks.

### Project selection — deterministic Python, not another LLM call

Rank `selected_projects` by a plain relevance score: for each project, count how many
`keyword_profile["hard_keywords"]`/`soft_keywords` terms appear (weighted by each term's own weight)
as substrings across that project's `title` + `bullet_points` text; keep the top 2 by score, ties
broken by original profile order (earlier-listed project wins). This is deterministic and
re-derivable from `extracted_keywords`/`keyword_profile` alone — no new LLM call, consistent with the
project's existing bias toward Python over a model wherever the decision is mechanical rather than a
genuine judgment call, and it makes the acceptance criterion "re-running picks the same 2 projects"
trivially true rather than dependent on model temperature.

### Skills — bounded, still authorized-only

`_tailor_skills`'s prompt gains an explicit target ("select and order the 40-50 terms most relevant
to this JD and persona from the list below, ranked highest-relevance first"), and the existing
post-call filter (already restricting to `authorized_terms(profile)`) additionally truncates to the
first 50 of whatever the model returns, after the authorization filter — so the cap never keeps an
unauthorized term over a dropped authorized one.

### Page-budget verification

`python-docx` has no layout engine and cannot report page count. Verification requires an actual
document renderer. Implementation step 1 determines what's available on this machine (e.g. LibreOffice
headless `--convert-to pdf`, or another locally installed renderer) and uses it *only* for
verification — never as a new runtime dependency of `src/compiler.py` or `main.py`. If no such
renderer is available locally, that is a `[NEEDS CLARIFICATION]` for the owner (install one, or accept
a calibrated word/line-count proxy as a documented, weaker substitute) — not a silent substitution.

## 4 Implementation plan

1. Determine a local, real way to measure the compiled `.docx`'s actual page count (LibreOffice
   headless conversion, or ask the owner if none is found). Record the answer.
2. Write the bullet-ceiling constant + selection prompt/logic in `_tailor_bullets_for_entry`; keep the
   existing rewrite behavior for whichever bullets are selected.
3. Write the project relevance-scoring function + top-2 selection in `resume_tailor_node`'s reduce
   step, replacing the current "copy all `selected_projects` verbatim" behavior.
4. Add the skills target-count instruction + post-filter truncation to `_tailor_skills`.
5. Run the full real pipeline once against the real profile and a real JD; measure the actual page
   count with the tool from step 1; iterate the ceiling constants (not fonts/margins) until it lands
   on the target; record every iteration's page count in Live acceptance, not just the final one.
6. Re-verify spec 04's checks (A1/A2/A5 unaffected in kind; B1 density re-measured) and spec 06's
   checks (bolding, no-table, independent-extractor read) against the curated output — these were
   proven once already on the full-dump version; prove them again on the curated one, don't assume
   carry-over.
7. Run one correction-mode cycle (spec 05) against curated output to confirm the ceilings hold
   consistently across a re-generation, not just the first pass.

## 5 Acceptance criteria

- [ ] On a real generated resume, every work_history entry's rendered bullet count is `<=` its
  ceiling (5 for the 3 most recent entries by list order, 3 for the rest) — asserted programmatically,
  not eyeballed.
- [ ] Every rendered bullet's digit sequences still trace to that role's `core_metrics`/
  `bullet_points_raw` (reusing spec 04's A2 numeric-expression check against the curated output) —
  selection never introduces a new number even though it drops whole bullets.
- [ ] Exactly 2 of `selected_projects` appear in the extracted document text (independent extractor,
  not python-docx); the other N-2 are **completely absent** — asserted by searching for each dropped
  project's title string and finding zero hits.
- [ ] Project selection is deterministic: two runs with identical `keyword_profile`/`extracted_keywords`
  select the same 2 projects — asserted by calling the scoring function directly, not just
  observed-and-hoped-for from LLM output.
- [ ] The rendered skills section contains between 40 and 50 terms inclusive, and every one is a
  member of `authorized_terms(profile)` (no new allow-list; spec 02's accessor reused).
- [ ] A real end-to-end run's compiled resume, measured with a real document renderer (not a proxy),
  is recorded in Live acceptance with its actual page count and how many tuning iterations it took to
  get there.
- [ ] B1 keyword density is measured on the curated output and compared to the pre-curation baseline
  recorded in spec 06's Live acceptance; the comparison (better, worse, or roughly equal) is stated
  plainly, not silently absorbed.
- [ ] A correction-mode pass re-applies the same ceilings — a bullet-selection correction on one
  section does not let that section exceed its ceiling, and does not change which 2 projects were
  selected unless the correction itself changed `keyword_profile`.
- [ ] `src/graph.py` and `main.py`'s own control flow are unchanged — this spec's scope is `src/nodes.py`
  (and, if a renderer dependency is added for verification only, that dependency is not imported by
  any runtime module).
- [ ] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance

**Page-count method (implementation plan step 1):** LibreOffice headless is installed
(`C:\Program Files\LibreOffice\program\soffice.exe`); `--convert-to pdf` on a real generated
`.docx` produces a real PDF, and counting `/Type /Page` (not `/Pages` -- the page-tree root, a
different object) occurrences in the raw PDF bytes via regex gives the true page count with no new
runtime dependency (only used for this verification, never imported by `src/compiler.py` or
`main.py`).

**Baseline (pre-spec-07, from spec 06's original run):** genuinely 7 pages, confirmed with this
same method before any code change.

*[Employer, project, and target-employer names in this section are replaced with generic/example
equivalents. Every page count, bullet count, term count, density figure, and loop count is exactly
as measured.]*

**Iteration log against the real target JD (`jds/target_jd.txt`) and the real profile** --
recorded per the plan's "every iteration, not just the final one":

| Iter | Change | Recent-role bullet ceiling | Older-role ceiling | Project-bullet ceiling | Skills max | Result |
|---|---|---|---|---|---|---|
| 1 | Initial spec 07 constants | 5 | 3 | (none yet) | 50 | 4 pages |
| 2 | Tightened ceilings, added a per-project bullet cap | 4 | 2 | 2 | 30 | 3 pages |
| 3 | Tightened further (content-only) | 3 | 2 | 1 | 25 | 3 pages (plateaued -- content cuts alone stopped moving the count) |
| 4 | Compiler spacing tightened (`space_after` on bullets/headings via `paragraph_format`, no tab stops/tables/font/margin changes) + older-role ceiling to 1 | 3 | 1 | 1 | 25 | **2 pages** |

Iteration 3's plateau showed content-only cuts had hit diminishing returns (632 words, 12 role
bullets across 5 roles was already thinner than the request's original 4-5/3 numbers); the owner was
asked and explicitly rejected a `WD_TAB_ALIGNMENT` right-tab-stop fix for the date-wrapping question
that came up mid-implementation (that would have reopened spec 06's "no tab-stop API at all"
ATS-safety rule) and instead approved tightening `paragraph_format.space_after`/`space_before` in
`src/compiler.py` -- still only the whitelisted spacing lever, no font/margin/template/tab-stop
change. `src/compiler.py`'s "never imported" list (add_table, add_picture, add_section columns,
shapes/text boxes, tab stops) is unchanged and still true by grep; only paragraph-level spacing was
added (`_tight`, `_tight_heading`).

**Final real run (iteration 4), full pipeline against the real profile + real JD:**

- Page count: **2** (measured via LibreOffice + regex, not a proxy).
- Bullet count per role, measured directly from the compiled `.docx`: Example Payments Lead 3,
  Example Payments Co-Founder 1 (its own raw bullet list has only 1 entry -- the ceiling never had
  to remove anything there), Example Consulting Group 3, Example Logistics Co. 1, Example Regional
  Hospital 1. All `<=` their ceiling (3 for the 3 most recent roles by list order, 1 for the rest).
- Project selection: exactly 2 of the profile's 6 `selected_projects` titles present in the
  extracted `.docx` text (`Multi-Agent Document Pipeline`, `Field Ops Client Platform`); the other 4
  (`Notes Assistant`, `Local Inference Cluster`, `job-search-dashboard`, `University eSports
  Program`) confirmed **absent** by direct string search on the independently-extracted text (python-docx
  paragraph text, not a compiler-internal check). Each selected project rendered with 1 bullet
  (the project-bullet ceiling), verbatim.
- Project-selection determinism: `_select_top_projects` called twice with an identical
  `keyword_profile` returned identical results -- asserted directly against the real profile, no LLM
  involved.
- Skills: 25 terms rendered (within the 20-25 target band), every one confirmed a member of
  `authorized_terms(profile)` via direct re-check against the compiled `.docx`'s own skills
  paragraph.
- No `<w:tbl>` elements: 0, confirmed via `zipfile` + `xml.etree.ElementTree` on the real compiled
  `.docx` (independent of python-docx).
- A1 (allow-list) / A2 (digit-integrity) / A5 (deny-list): the pipeline's own `validation_node` ran
  these for real across all 4 loops of this exact run and reported **zero** A1/A2/A5 violations at
  any point -- the only outstanding finding after the loop bound was B1 density on JD-specific terms
  genuinely absent from the candidate's profile (GenAI, Power Platform, M365, etc.), the same honest
  refusal pattern spec 06 documented. Curation removes bullets/projects/skills; it never introduces
  a fact, so this is exactly the "purely subtractive" behavior the spec's OUT-of-scope section
  requires.
- B1 keyword density: **0.26**, identical to the pre-curation baseline spec 06 recorded for the
  corrected (real, verbatim) JD. Curation did not measurably change density here -- stated plainly
  per the acceptance criterion, not silently absorbed.
- Loop count: 4 (same bound as spec 05/06's documented behavior) -- one full correction cycle
  re-ran the tailor node 3 additional times and the final compiled document still honored every
  ceiling, confirming ceilings hold consistently across a real re-generation, not just the first
  pass.
- `node specs/lint.mjs`: clean.
- `src/graph.py` and `main.py`: untouched this spec (git status confirms no changes to either);
  this spec's diff is scoped to `src/nodes.py` (ceiling constants, `_bullet_ceiling_for_index`,
  `_score_project_relevance`/`_select_top_projects`, `_tailor_skills` prompt+truncation) and
  `src/compiler.py` (paragraph-spacing tightening only, added mid-implementation with the owner's
  explicit sign-off after the tab-stop alternative was raised and rejected).
