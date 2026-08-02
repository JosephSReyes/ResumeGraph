# ResumeGraph Specs

Spec-driven development for ResumeGraph — a local, type-safe multi-agent resume and cover letter
generation system. Orchestrated with LangGraph in Python, running against a local OpenAI-compatible
inference cluster (Qwen3.6-27B at `http://localhost:8181/v1`, temperature 0.1).

Structure adapted from an earlier project's specs folder and the `spec-driven-dev` skill.

## Vocabulary (the invariant part)

- Exactly three states: **`done`** · **`not-completed`** · **`parked`**. **The folder is the state.**
  Frontmatter `status:` and folder location must agree, or `node specs/lint.mjs` fails. Run it after
  any status or folder change.
- A `done` spec in `Completed/` must carry a `## Live acceptance` section recording what was
  actually observed — real command output, real generated text — not a restatement of the criteria.
- A spec is not done when the code is written. It is done when its live acceptance is real.
- Genuine ambiguity is marked inline as `[NEEDS CLARIFICATION: ...]` rather than silently assumed.
  Finding one mid-implementation means stopping to ask, not guessing. Lint blocks any `done` spec
  that still carries one. **None are currently open** — spec 02's keyword-weighting question was
  resolved by the owner on 2026-07-29 in favor of a ninth `keyword_profile: dict` state field; a
  mid-implementation question in spec 07 (fix date-wrapping via a right tab-stop, or via spacing
  only) was resolved by the owner on 2026-07-30 in favor of spacing only, preserving the "no
  tab-stop API at all" ATS rule.
- This file is the living index. Update a spec's row whenever its status changes.

## Section shape

`## 1 Why now` · `## 2 What` (including an `### OUT of scope` list, which is load-bearing) ·
`## 3 Design` · `## 4 Implementation plan` · `## 5 Acceptance criteria` (each independently
checkable) · `## 6 Status`.

## The build order is the phase order

These six specs are one chronological execution path, not an independent backlog. **Build them in
order — 01 → 02 → 03 → 04 → 05 → 06 — and do not generate code for a later phase while an earlier
one is open.** Each spec's Out-of-scope list names the next phase's work explicitly so that
"getting a head start" reads as a scope violation rather than as helpfulness.

The 6-phase build is complete. Spec 07 was a **post-build enhancement**, not part of that strict
chain — it depended on specific completed specs (02, 03, 04, 06) rather than the whole sequence, and
future enhancement specs (08+) follow the same pattern: depend explicitly on whichever prior specs
they touch, rather than assuming a new linear chain.

### Not completed

*(none)*

### Completed

| # | Spec | Phase | Effort | Depends on |
|---|------|-------|--------|------------|
| 01 | [Environment bootstrapping & local cluster config](Completed/01-environment-bootstrap.md) | 1 | S | nothing |
| 02 | [State management & master profile schema](Completed/02-state-and-data-layer.md) | 2 | S | 01 |
| 03 | [Analytical & tailoring nodes (Agents 1-3)](Completed/03-analysis-and-tailoring-nodes.md) | 3 | L | 01, 02 |
| 04 | [Validation gatekeeper (Agent 4)](Completed/04-validation-gatekeeper.md) | 4 | L | 02, 03 |
| 05 | [Graph compilation & cyclic routing](Completed/05-graph-compilation-routing.md) | 5 | M | 02, 03, 04 |
| 06 | [Document assembler & execution pipeline](Completed/06-document-assembler-pipeline.md) | 6 | M | 02-05 |
| 07 | [Resume curation & page-budget enforcement](Completed/07-resume-curation-page-budget.md) | 7 | M | 02, 03, 04, 06 |
| 08 | [JD history archive](Completed/08-jd-history-archive.md) | 8 | S | 06 |

### Parked

*(none)*

## The two standing constraints

Stated once here and restated as an acceptance criterion in every spec that can violate them.

**1. Zero hallucination is structural, not aspirational.** `data/master_profile.json` is the sole
factual authority. No agent may introduce a tool, metric, employer, date, title, or credential that
is not in it, and no code path anywhere in this system writes to it. If a validation finding names a
fact the candidate genuinely has, the *candidate* adds it to the profile by hand. The system never
edits its own source of truth.

The strongest form of this rule is **injection over instruction**: `company`, `role_title`,
`start_date`, `end_date`, `location`, `metadata`, and `education_and_certifications` are written into
the output by Python, read straight from the master profile, and are absent from every model response
schema (spec 03). The test for whether this was implemented correctly is spec 03's
prompt-independence criterion — delete the rule from the prompt and the facts must still be right.

The rule has two sides, and the profile carries both. `global_immutable_skills` is the **allow-list**
(spec 04, check A1): a term not in it cannot appear. `prohibited_claims` is the **deny-list**
(check A5): twelve terms already examined and ruled out, each with the candidate's own rule text
naming the honest adjacent framing. The deny-list exists because a JD keyword is exactly what a
helpful model bridges to — the migration source records a real fabricated Kubernetes bullet caught in
a live interview — and because a density shortfall on a skill the candidate lacks is the correct
outcome, not a defect to tune away.

**2. ATS layout safety is structural, not instructed.** The compiler (spec 06) must contain no code
path capable of emitting a table, a column, a text box, a tab-aligned pair, or an image. "We don't
use tables" enforced by convention is one refactor away from being false; "the module never imports
`add_table`" is checkable with grep and is the form this rule takes here.

## The dual-gatekeeper design, mapped to specs

The system targets two independent readers, and the specs split cleanly along that line:

- **ATS-Approved** — single-column flat layout (spec 06's structural rule), ≥80% hard-keyword
  density (spec 04, Layer B1), no keyword text inside geometric containers (spec 06). The keyword
  set that density is measured against is produced by Agent 1 (spec 03) and is a contract between
  those two specs.
- **Recruiter-Approved** — business metrics replacing task descriptions and bolded for the 6-second
  scan (spec 03 writes them, spec 06 renders them), and a confident narrative voice with every
  defensive disclaimer, gap apology, and hedge stripped (spec 03's prohibition list, spec 04's
  Layer B2 semantic backstop).

Both halves depend on the same guardrail: an impressive metric that is not in the master profile is
a fabrication, and Layer A rejects it regardless of how well it scans.

## Conventions

- The cluster at `localhost:8182` is operated **outside** this repo. No spec starts, configures, or
  health-manages it; specs read its address from `.env` and fail loudly when it is unreachable.
- Nothing leaves the machine. No web calls, no hosted API fallback, no telemetry — a silent fallback
  to a remote model would break the premise the whole system is built on.
- Real candidate data (`data/master_profile.json`) and real target JDs (`jds/target_jd.txt`) are
  gitignored; the repo carries `.example` twins for shape only.
- Nothing auto-submits anything. The system produces drafts for the candidate to read and send.
- Per-phase implementation notes live in [`PROGRESS.md`](PROGRESS.md).
