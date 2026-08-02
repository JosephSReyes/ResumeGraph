# ResumeGraph — Spec Implementation Progress

**Status: the 6-phase build is done (2026-07-30); spec 07 (post-build enhancement) is also done
(2026-07-30, same day).** `python main.py` runs the whole pipeline end-to-end from a real target JD
to two `.docx` files in `output/`. The real acceptance run in spec 06 surfaced a real follow-on
problem — the compiler faithfully rendered *everything* in the master profile (37 bullets, 6
projects, ~142 skills onto a real 7-page document), which was correct-but-not-curated; spec 07
(`specs/Completed/07-resume-curation-page-budget.md`) added a selection/curation layer plus compiler
spacing tightening that brought a real end-to-end run down to 2 pages. Specs 01-07 below are the
historical record and should not be re-edited; spec 08+ is where new requirements go.

Tracks the chronological 6-phase build (01 → 06). Each spec may be implemented by a fresh subagent
with no memory of prior phases — it re-derives everything from this file, its own spec file, and
repo state. Update this file at the end of every spec iteration so the build survives context
resets.

**Build order is not negotiable.** Do not open a later phase while an earlier one is incomplete;
each spec's Out-of-scope list names the next phase's work so that jumping ahead is visible as a
scope violation.

| # | Spec | Phase | Status | Files touched | Notes |
|---|------|-------|--------|---------------|-------|
| 01 | Environment bootstrapping | 1 | done | `.gitignore`, `requirements.txt`, `.env`/`.env.example`, `main.py`, `src/*.py` stubs, `data/master_profile.example.json`, `jds/target_jd.example.txt` | Chat endpoint corrected from the spec's assumed `:8182` to `:8181` (real cluster topology: `:8182` is embed-only, `:4000` LiteLLM pool has zero deployments right now). `LLM_MODEL=qwen3.6-27b`. Live smoke test passed against `:8181`. `git init` done; `.gitignore` verified to exclude the real `data/master_profile.json`. |
| 02 | State & master profile schema | 2 | done | `src/state.py` | `GenerationState` (9 fields, `strict=True` config) + `MasterProfile`/nested models + `load_master_profile`/`authorized_terms`/`prohibited_terms`. Verified against the real profile: 5 work_history / 6 selected_projects / 12 prohibited_claims / 9 skill categories / 142 authorized terms, disjoint from the 22 prohibited-term keys. `data/master_profile.example.json` needed no changes — spec 01 already wrote it to the finalized shape. |
| 03 | Analytical & tailoring nodes | 3 | done | `src/nodes.py`, `.env`/`.env.example` (`LLM_REQUEST_TIMEOUT` 120→300), `scripts/start-chat-model.ps1` (new) | `get_llm()` + 3 nodes, `with_structured_output(method="json_schema")` throughout. Two live bugs found & fixed: (1) thinking-off caused real text corruption (curly apostrophe → `�`) — fixed via an explicit ASCII-punctuation prompt rule; (2) a digit-derivation hallucination ("3 co-founders" → "2 other founders") — fixed via an explicit no-arithmetic-on-metrics rule. Correction-mode section IDs use `experience:<i>` (not `experience[i]` — the `]` collided with the `[SECTION:...]` tag's own bracket and silently truncated). `get_llm()` disables model "thinking" per-request via `extra_body` (~4x+ speedup, re-verified clean after the two fixes). New standalone launcher added because the shared inference cluster crashed once under GPU contention from an unrelated scheduled workload on the same GPU (a periodic, GPU-heavy image-generation task). `scripts/start-chat-model.ps1` starts just the chat model, independent of the shared cluster launcher. |
| 04 | Validation gatekeeper | 4 | done | `src/nodes.py` (`validation_node` + A1-A5/B1-B3 helpers, `COMMON_WORDS`) | A1: 212→0 false positives via 3-pass consumption (global allowlist + per-entry source text + small `COMMON_WORDS`). A2: 14→0 via calibrated numeric-expression extractor + 3 exclusion filters. Found & fixed a `\b`-boundary bug affecting any authorized term starting/ending in punctuation (`.NET Core`, `(MCP)`, `C++`) — same fix applied to A1's consumption and A5's deny-list scan. Found & fixed a B2/B3 LLM false positive flagging ordinary letter-closing language as "enthusiasm-as-substitute." Found & fixed a cross-spec gap: spec 03's `_parse_validation_errors` silently dropped a well-formed `[SECTION:resume]` tag (B1's whole-document finding) since no per-section branch matched it — added a `"resume"` sentinel that forces a full tailor rerun. |
| 05 | Graph compilation & routing | 5 | done | `src/graph.py` (new) | `build_graph()` + `route_after_validation` + transition-logging wrappers around the 4 existing nodes. Found & resolved a genuine self-contradiction in spec 05's own text: its `>=` router pseudocode gives 3 total validation calls at bound, but its acceptance criteria claim 4 ("initial + 3 corrections"). Owner chose the "4 total calls" reading; router uses `> MAX_CORRECTION_LOOPS`, so a fully-exhausted run's final `loop_count` is 4, not the spec's stated 3 (documented in spec 05's Live acceptance, including the corrected router unit-test case). Real clean run achieved on a JD tightly matched to the candidate's actual domain (`loop_count==1`, zero errors); a real forced-cycle demo (inject fake "Snowflake" mention, real correction, real re-validation) confirmed the cycle actually fixes things. |
| 06 | Document assembler & pipeline | 6 | done | `src/compiler.py` (new), `main.py`, `jds/target_jd.txt` (new, real, gitignored) | `compile_resume`/`compile_cover_letter`, reusing spec 04's `_NUMERIC_EXPR_RE` for bullet bolding (added a shared `keyword_density()` helper in `nodes.py` so `main.py`'s report doesn't re-derive B1's arithmetic). Found & fixed: (1) a duplicate contact header in the cover letter (Agent 3's letter text already bakes in its own header); (2) a `UnicodeEncodeError` crashing the run on the `⚠` character on this Windows console's cp1252 stdout — fixed via `sys.stdout.reconfigure(encoding="utf-8")`. Independent (non-python-docx) `.docx` verification via stdlib `zipfile`+`ElementTree` confirmed 0 `<w:tbl>` elements and 0 dropped strings. **Real end-to-end run** against a real Senior Platform Engineer posting and the real profile: correctly hit the 3-loop bound and shipped a failing-but-honest draft (JD wants "Power Platform," on the candidate's own deny-list; confirmed absent from both documents). First pass used a JD text later found to be a reconstruction, not a verbatim copy (its own source file said so); re-fetched the real posting from Workday's CXS API (`curl .../wday/cxs/<employer>/External/job/...`, since the page itself is JS-rendered and returned empty via WebFetch) and re-ran for real — final recorded density 0.26 against the actual posting text. See spec 06's Live acceptance for the full correction. |
| 07 | Resume curation & page-budget enforcement | 7 | done | `src/nodes.py`, `src/compiler.py` | Bullet ceiling per role (recency-based: 3 for the 3 most recent `work_history` entries by list order, 1 for the rest — a deliberate generalization over the literal name-based request that motivated this spec), deterministic top-2 project selection by keyword-relevance score (no new LLM call — `_score_project_relevance`/`_select_top_projects`), a 1-bullet-per-project cap, and a 20-25 term skills ceiling. Real page count measured via LibreOffice headless `--convert-to pdf` + counting `/Type /Page` regex matches in the raw PDF bytes (dependency-free, verification-only, never imported by runtime modules). Took 4 real iterations against the real profile + real JD to land on 2 pages: 7 (baseline) → 4 → 3 → 3 (plateau) → 2, the last drop coming from tightening `paragraph_format.space_after`/`space_before` in `src/compiler.py` (not fonts/margins/tab-stops). A tab-stop-based fix for date-line wrapping was proposed mid-implementation and explicitly rejected by the owner to preserve spec 06's "no tab-stop API at all" ATS-safety rule; spacing-only tightening was used instead. Final run: B1 density 0.26 (identical to spec 06's baseline — curation didn't hurt it), zero A1/A2/A5 violations across all 4 real correction loops, 0 `<w:tbl>` elements, project-selection determinism confirmed directly. See `specs/Completed/07-resume-curation-page-budget.md`'s Live acceptance for full iteration-by-iteration detail. |

## Cross-phase contracts (break one and a later phase fails silently)

These are the agreements between specs. Each is asserted in the acceptance criteria of the spec that
depends on it, but they are collected here because they are what a fresh subagent implementing phase
N would otherwise have to reconstruct from phase N-1's code.

| Contract | Producer | Consumer |
|---|---|---|
| `keyword_profile` holds hard/soft/weights; `extracted_keywords` is **derived** from it in Python | 03 (Agent 1) | 04 (B1 scopes its 80% to `hard_keywords` and ranks missing terms by weight), 03 (Agents 2-3 read `priority_ratio`) |
| Immutable facts are **injected by Python during reduce** and absent from every response schema | 03 (Agent 2) | 04 (A4 re-asserts it), 06 (renders them as-is) |
| `tailored_resume_json` mirrors the master profile's top-level shape | 03 (Agent 2) | 04 (all Layer A checks), 06 (compiler) |
| `[SECTION:…]` tags in errors match the tailor's re-runnable section IDs | 04 (Layer C) | 03 (correction mode), 05 (cycle) |
| `validation_errors` is **replaced** per pass, never accumulated | 04 | 05 (router), 03 (correction feedback) |
| `loop_count` is written **only** by the validation node | 04 | 05 (the 3-loop bound) |
| The numeric-expression pattern has exactly one definition | 04 (A2 metric check) | 06 (metric bolding) |
| A correction pass with no resume-section errors makes zero tailor LLM calls | 03 | 05 (cheap letter-only cycles) |
| `authorized_terms()` / `prohibited_terms()` are defined once, in the loader | 02 | 04 (A1 allow-list, A5 deny-list), 03 (writer prompts) |
| `core_metrics` is the per-role numeric authority — every number in a bullet appears in it | 02 (data) | 04 (A2 per-entry scoping) |
| `master_profile.json` is read-only, system-wide | 02 | every phase |

## Decisions (owner-approved 2026-07-29)

1. `GenerationState` carries a ninth field, `keyword_profile: dict`, holding Agent 1's
   hard/soft/weight breakdown. `extracted_keywords` is derived from it in Python.
2. Agent 3 (Cover Letter Writer) executes in **Phase 3**, so Phase 4's anti-apology scan has real
   letter output to validate.
3. Approved additions to the runbook's structure: `python-dotenv` as a fifth dependency, an explicit
   `output/` directory, and committed `.example` twins for the profile and JD.
4. Immutable facts (dates, companies, titles, locations, contact, education, certifications) are
   injected into state by Python during the reduce pass and are absent from every model response
   schema — LLM output dependency for those fields is removed, not constrained.
5. The compiler imports no table, image, shape, or tab-stop API at all. Verified by grep, by
   unzipping `word/document.xml` for `<w:tbl>`, and by an independent (non-python-docx) text
   extractor.
6. Layer A1 uses consume-authorized-spans-first, with a single `COMMON_WORDS` frozenset of ordinary
   English words. Its intersection with the profile's tools/skills must be empty — no technology
   name may ever be allowlisted.
7. **Profile schema superseded.** `data/master_profile.json` was migrated from the legacy `cv.md` in
   the new layout (global skills, `professional_summary`, per-role `core_metrics`,
   `prohibited_claims`). Specs 02, 03, and 04 updated to match. Neither `professional_summary` nor
   `prohibited_claims` may be dropped.
8. **Dates are `MMM YYYY`** (`Dec 2021`), not `YYYY-MM`. The validator accepts that form plus the
   literal `Present` in `end_date` only. Values are printed, never computed with.
9. **A2 exclusion filters** approved: version/model identifiers bound to a technical token, calendar
   years 1900-2100, and C1/C2/C4 tier designations. Skip rules, not pass rules.

### Migration findings carried forward (from the `cv.md` → `master_profile.json` pass)

- **AKS/Kubernetes was excluded from the profile** despite appearing in the format template. `cv.md`
  records it as a fabricated overclaim (Helm/Ingress/service-mesh bullets) caught and walked back in
  a live interview. It is entry 4 of `prohibited_claims`. This is the concrete case A5 exists for.
- **Two unresolved source conflicts** left in the candidate's own data, flagged not auto-resolved: a
  migration count (`40+` in two places, `30+` in one) — profile uses `40+`; and an industry-average
  comparison (`85%` vs "upper 80s to low 90s") — profile uses `85%`.
- **The most recent employer is two work-history entries**, not one, so the Dec 2021 - Aug 2025
  co-founder period does not read as an unexplained overlap with the concurrent role.
- **Not migrated, available if wanted:** the 2014-2018 university paid roles (mathematics tutor,
  student CS instructor) exist in `cv.md` but are represented only inside the University eSports
  Program project entry rather than as their own `work_history` row.

## Resolved questions

- **Spec 03** — the local cluster supports both `response_format: json_object` and the stricter
  `response_format: json_schema` (strict) natively. Spec 03 uses LangChain's
  `with_structured_output(Model, method="json_schema")` uniformly — spec 04's structured-output path
  should match this rather than re-deriving it.
