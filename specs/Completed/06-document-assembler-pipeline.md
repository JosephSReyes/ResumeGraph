---
spec: 6
title: Single-column .docx compiler and the main.py execution pipeline
status: done
---

# Spec 06 — Document Assembler & Execution Pipeline

**Phase:** 6/6 · **Effort:** M
**Depends on:** specs 02-05 (the compiled graph and the final-state shape)

## 1 Why now

This is where the ATS-Approved half of the system stops being a policy and becomes a file. Every
upstream check operates on JSON; an ATS parses a `.docx`. The gap between those two is exactly where
the layout failures the system exists to prevent get introduced — a two-column header, a skills
table, a text box holding the contact block. python-docx makes all three of those trivially easy to
write, which is precisely why the compiler's structure, not its instructions, has to rule them out.

The pipeline is also the first time the system exists as one command. Until `main.py` runs
end-to-end from `jds/target_jd.txt` to `output/`, the previous five phases are components.

## 2 What

1. `src/compiler.py` — `tailored_resume_json` → a flat, single-column `.docx`; the cover letter text
   → a second `.docx`.
2. `main.py` — load inputs, invoke the graph, compile the outputs, report.

### OUT of scope (load-bearing — do not silently expand)

- **PDF generation.** `.docx` only, per the architecture. PDF is a separate concern with a separate
  dependency.
- **Templates, themes, or a visual brand.** One layout. The recruiter-facing value here comes from
  the *content* (metrics, verbs, density) that specs 03-04 produce; a decorated container for it is
  the failure mode this system was designed against.
- **Any use of tables, columns, text boxes, headers/footers, shapes, or images.** Not "avoided" —
  the compiler must contain no code path capable of emitting them. This is the ATS guarantee and it
  is structural.
- **Re-validating content.** Spec 04 already ran. The compiler renders what it is given, faithfully.
  A second content check here would be a second source of truth.
- **A CLI with flags, config, or multiple modes, or a GUI/web interface.** `python main.py` reads
  the two fixed paths from the architecture and runs. Argument parsing is speculative until there is
  a second way to run it.
- **Batch processing multiple JDs.** One JD per invocation.
- **Editing the master profile from a validation finding.** If A1 flags a real tool the candidate
  actually has, the candidate adds it to `data/master_profile.json` by hand. The system never writes
  to its own factual authority (spec 02's immutability contract).

## 3 Design

### `src/compiler.py`

Two functions: `compile_resume(resume_json, out_path)` and
`compile_cover_letter(letter_text, contact, out_path)`.

**The flat-linear rule.** Every element is a top-level paragraph in a single body flow, added in
reading order. The only python-docx APIs used are `Document()`, `add_paragraph()`, `add_run()`,
`run.bold`, `run.italic`, paragraph `style`, and `paragraph_format` spacing. `add_table`,
`add_picture`, `add_section` with column settings, and any shape or text-box API are not imported
and not called — stated as a comment at the top of the module naming the ATS rule each one violates,
so a later "small improvement" reads as a rule violation in the diff.

**Structure**, in order:

```
Name                                  (paragraph, bold, larger size)
email | phone | location | links      (ONE paragraph, pipe-separated inline text)
PROFESSIONAL SUMMARY                  (heading paragraph)
<summary prose>                       (paragraph)
WORK EXPERIENCE                       (heading)
  Title, Company                      (paragraph, bold)
  Location | YYYY-MM – YYYY-MM        (paragraph, italic)   ← separate line, NOT right-aligned
  • bullet                            (List Bullet style)
SKILLS
  Category: item, item, item          (one paragraph per category, comma-separated inline)
EDUCATION / CERTIFICATIONS / PROJECTS (same pattern)
```

Two details carry most of the ATS risk and are called out because both are the *conventional* way to
do it and both are wrong here:

- **The contact line is one paragraph**, not a left/right tab-stop arrangement. Tab-aligned contact
  blocks are a standard resume idiom and they parse as columns.
- **Dates go on their own line under the title**, not right-aligned on the title line. Right-aligned
  dates via a tab stop or a 2-cell table are the single most common way a "single-column" resume is
  actually two columns at parse time.

**Metric emphasis (the recruiter-facing half).** The system's stated strategy is bolded, high-density
business metrics for the 6-second scan. The compiler bolds the numeric expressions inside bullets by
splitting the bullet text into runs at each numeric expression and setting `bold=True` on those runs
only. Bolding is applied by matching the numeric patterns spec 04's A2 check already defines —
**reuse that pattern constant, do not write a second one**, or the two will diverge and the compiler
will bold something the validator never verified. Emphasis is applied at render time, never stored
as markup in the JSON (spec 03).

### `main.py`

```
1. Load .env.
2. Read jds/target_jd.txt        → fail loudly with the path if missing or empty.
3. load_master_profile("data/master_profile.json") → fail loudly on schema error (spec 02).
4. Build the initial GenerationState.
5. graph.invoke(state)           → the run; transitions print as they happen (spec 05).
6. Compile both documents into output/ .
7. Report.
```

**Output naming:** `output/resume_<slug>_<YYYYMMDD>.docx` and
`output/cover_letter_<slug>_<YYYYMMDD>.docx`, where `<slug>` derives from the target company/role
Agent 1 identified in the persona, falling back to `target` when it cannot be resolved. Dated
filenames mean a second run against a revised JD does not silently overwrite the version already
sent.

**The report** is the last thing a human reads before sending an application, so it states plainly:
the two output paths, the final keyword density figure, the loop count, and — the load-bearing part
— **any outstanding `validation_errors`, printed in full**, under an unmissable header:

```
⚠  THIS DRAFT DID NOT PASS VALIDATION — 2 outstanding issues after 3 correction attempts:
   [SECTION:experience[1]] [LAYER:A1] Tool "Terraform" not present in master profile.
   ...
   Review before sending. Fix by editing data/master_profile.json (if the fact is real)
   or by editing the .docx directly (if it is not).
```

Spec 05's bound deliberately emits a failing draft; this report is what keeps that from being a
silent failure. A run that exits with outstanding errors also exits non-zero, so the failure is
visible to anything scripting around it.

## 4 Implementation plan

1. Write `compile_resume` against a hand-built `tailored_resume_json` fixture — no graph, no model.
   Open the result in Word and in LibreOffice and look at it.
2. Add the metric-bolding run splitter, importing the numeric pattern from spec 04's module.
3. Write `compile_cover_letter`: the same contact block, a date line, the letter body split into
   paragraphs on blank lines, a sign-off. No bolding.
4. **Parse verification.** Extract text from both generated `.docx` files with an independent
   reader and confirm the reading order matches the visual order and that no field is merged with a
   neighbor. `python-docx` reading back its own output is not sufficient evidence here — it will
   reproduce the authoring structure regardless of how a third-party parser would flatten it. Use a
   separate extractor (`docx2txt`, or unzip `word/document.xml` and read the `<w:t>` sequence
   directly) and record the extracted text in Live acceptance.
5. Write `main.py`; run the full pipeline against the real JD and the real master profile.
6. Run once with a deliberately mismatched JD to exercise the failing-draft report path and the
   non-zero exit.

## 5 Acceptance criteria

- [x] `grep -nE "add_table|add_picture|add_shape|textbox|add_section|tab_stops|WD_TAB" src/compiler.py`
  returns nothing except the module-header comment that names them as forbidden.
- [x] Text extracted from the generated resume by an **independent** extractor (not python-docx)
  reads in the correct order top to bottom, with the contact fields on one line, no field merged
  into a neighbor, and dates on their own line. The extracted text is recorded verbatim in Live
  acceptance.
- [x] `word/document.xml` from the generated `.docx` contains no `<w:tbl>` element — asserted by
  unzipping and grepping, not by trusting the API surface.
- [x] Every numeric expression in every rendered bullet is bold, and no non-numeric text is bolded
  inside a bullet — verified on a real generated document.
- [x] The bolding pattern is imported from spec 04's module; `grep` shows one definition of the
  numeric pattern in the codebase.
- [x] Every string in `tailored_resume_json` appears in the extracted document text — nothing is
  silently dropped by the compiler.
- [x] The cover letter renders as a single-column document one page long at default margins.
- [x] `python main.py` with a valid JD and profile writes both dated files to `output/`, prints both
  paths and the final density figure, and exits 0.
- [x] `python main.py` with `jds/target_jd.txt` missing fails immediately, names the missing path,
  and makes zero LLM calls.
- [x] A run that ends with outstanding `validation_errors` prints the full error list under the
  warning header, still writes both documents, and exits non-zero.
- [x] A second run on the same day against a revised JD does not overwrite the first run's files
  (or, if the slug and date collide, the collision behavior is documented and deliberate).
- [x] The full pipeline has been run end-to-end against the candidate's **real** master profile and
  a **real** target JD; the resulting resume has been read by a human, and every tool, metric, date,
  and title in it confirmed present in the master profile. Recorded in Live acceptance.
- [x] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance (2026-07-30)

### Real target JD sourced (this repo didn't have one yet)

*[Throughout this Live acceptance section, the target employer, the role title, and the candidate's
own identifying values are replaced with generic/example-profile equivalents. Every count, timing,
error string, exit code, and behavioral observation is exactly as recorded.]*

`jds/target_jd.txt` didn't exist before this spec (only the example was committed, correctly).
Initially sourced from a real, already-researched job posting saved in a separate personal
job-search project (that project's own `jds/` folder, outside this repo): Example Health Systems,
Senior Platform Engineer, Strategy and Architecture team.

**Correction (2026-07-30, same day):** the owner noticed the saved JD text didn't match the live
posting at
`https://example-employer.wd1.myworkdayjobs.com/External/job/Senior-Platform-Engineer_R-00000`. The
source file's own header explained why: *"Text reconstructed from earlier JD quotes + aggregator
search digests"* — it was never a verbatim copy, just an approximation assembled from partial quotes
in an earlier research pass. `WebFetch` returned an empty shell for the live URL (Workday career
pages are client-side-rendered; no browser-automation tool was available in this session). Workday's
underlying CXS API, called by the page's own JavaScript, was reachable directly and returned the real
posting verbatim: `curl "https://example-employer.wd1.myworkdayjobs.com/wday/cxs/example-employer/External/job/Senior-Platform-Engineer_R-00000" -H "Accept: application/json"`.
Parsed the HTML `jobDescription` field into plain text (stdlib `html`/`re`, no new dependency),
trimmed the trailing EEO/legal boilerplate (not part of the actual role requirements), and replaced
`jds/target_jd.txt` with the accurate text. The full pipeline was re-run for real against the
corrected JD; sections 6-7 below reflect that corrected run. Confirmed gitignored throughout
(`git check-ignore -v jds/target_jd.txt`).

### Real bugs found and fixed during this spec

1. **Duplicate contact header in the cover letter.** Agent 3's `tailored_cover_letter` (spec 03)
   already bakes in its own full header (name/contact/date/recipient block) as part of the generated
   prose — confirmed across every real letter this project has generated. `compile_cover_letter`'s
   first draft additionally prepended a second, separate contact block from the `contact` parameter,
   producing a visibly duplicated header. Fixed by rendering `letter_text` faithfully as given and
   not adding a second header; `contact` is kept in the function signature for spec compatibility but
   isn't used while Agent 3 keeps including its own.
2. **`UnicodeEncodeError` crashing the run at the very last line.** `print()`-ing the warning report's
   `⚠` character crashed on this Windows console's default cp1252 stdout encoding — right after all
   real generation work had already finished. Fixed with `sys.stdout.reconfigure(encoding="utf-8")` at
   module load, which lets the exact character from the spec's own illustrated report format print
   safely rather than needing to be swapped for a plain-ASCII substitute.
3. **Wrong example-file name in the missing-JD error message** (`jds/target_jd.txt.example` instead of
   `jds/target_jd.example.txt`) — caught by literally running the failure path, fixed.

### Independent-extractor decision

Spec 06 names `docx2txt` or unzip-and-read-`<w:t>` as acceptable. `docx2txt` isn't one of the
project's fixed 5 dependencies; used the stdlib `zipfile` + `xml.etree.ElementTree` approach instead
— genuinely independent of `python-docx` (a fully separate code path), zero new dependencies.

### 1. Independent-extractor text, real generated resume (verbatim, 90 paragraphs)

Confirmed: reading order top-to-bottom matches visual order; contact fields
(`alex.sample@example.com | (555) 123-4567 | Springfield, IL (Remote) | linkedin.com/in/alex-sample
| github.com/alex-sample`) all on one paragraph, no field merged into a neighbor; every
work-experience entry's dates are their own paragraph directly under the title line (e.g.
`"Remote | Aug 2025 - Present"`), never right-aligned/tab-stopped. `<w:tbl>` count: 0 (confirmed both
via the independent extractor and a direct `<w:tbl` substring count against the raw XML bytes — 0 in
both the resume and the cover letter). Full paragraph-by-paragraph text was captured; representative
excerpts:
```
0: 'Alex Sample'
1: 'alex.sample@example.com | (555) 123-4567 | Springfield, IL (Remote) | linkedin.com/in/alex-sample | github.com/alex-sample'
5: 'Lead AI Architect & COO, Example Payments Inc.'
6: 'Remote | Aug 2025 - Present'
7: 'Architected a production multi-agent LLM platform using LangGraph, DeepAgents, and FastAPI to automate payment eligibility and billing end-to-end, driving a 99.5%+ net billable collection rate for every client account against an industry average of 85%.'
```
*(Identity, employer, and industry wording in these four paragraphs are the example profile's; the
paragraph indices, the one-paragraph contact line, the separate date paragraph, and the numeric
expressions that section 2's bolding check operates on are as generated.)*
(A console-display "mojibake" scare during this check — `�` appearing when printing real em-dash
text — was traced to this Windows console's own codepage limitation on `print(repr(...))`, not real
data corruption: `hex(ord(c))` on the actual decoded XML text confirmed genuine `U+2014` em-dash
characters throughout and zero `U+FFFD` replacement characters. Lesson: verify encoding claims by
codepoint, never by trusting a printed `repr()` on this console.)

### 2. Bolding verification (real document, scoped to `List Bullet`-styled paragraphs only)

Every run inside a bullet paragraph that is a pure numeric-expression match (per `_NUMERIC_EXPR_RE`,
imported from `src.nodes`, not redefined) is bold; no other run inside a bullet is bold. 0 violations
on the real generated resume. (A first pass of this check flagged project/job **title** lines as
"bolded but not numeric" — those are deliberately bold in full, same as `Title, Company` lines; not a
bolding-rule violation since the rule is scoped to bullet paragraphs specifically, per the spec's own
wording. Test corrected to scope by paragraph style.)

### 3. Every JSON string present in extracted text

Every `contact`/`summary`/experience title+company+bullets/skill/degree/certification/project field
in the real `tailored_resume_json` was checked for presence in the extracted paragraph text: **0
missing**.

### 4. `python main.py` — valid path, exit 0

Run against a well-matched synthetic JD (reused from spec 05's testing) + the real profile:
```
-> keyword_extractor_node (loop 0)
-> resume_tailor_node (loop 0)
-> cover_letter_node (loop 0)
-> validation_node (loop 0)
   0 outstanding errors

Resume:       output\resume_senior-ai-architect_20260730.docx
Cover letter: output\cover_letter_senior-ai-architect_20260730.docx
Keyword density: 0.87
Loop count: 1

Validation passed clean.
EXIT CODE: 0
```
(These two demonstration files were deleted after the check — the real deliverable in `output/` is
the real-JD run below.)

### 5. `python main.py` — missing/empty JD, immediate failure, zero LLM calls

```
ERROR: target job description not found at 'jds/target_jd.txt'.
Paste the target job posting into jds/target_jd.txt (see jds/target_jd.example.txt for the shape) and re-run.
```
exit 1. Empty-file case: `ERROR: 'jds/target_jd.txt' exists but is empty.`, exit 1. Both checked
before `load_master_profile`/`graph.invoke` are ever reached — zero LLM calls by construction.

### 6. Outstanding-errors path — real run, exit non-zero, both docs still written

**This is the real, full acceptance run**, re-run after the JD correction above, against the
candidate's real master profile and the actual verbatim posting (fetched from Workday's CXS API):
```
-> keyword_extractor_node (loop 0)
-> resume_tailor_node (loop 0) ... validation_node (loop 0)   5 outstanding error(s); ALL
-> resume_tailor_node (loop 1) ... validation_node (loop 1)   1 outstanding error(s); ALL
-> resume_tailor_node (loop 2) ... validation_node (loop 2)   5 outstanding error(s); ALL
-> resume_tailor_node (loop 3) ... validation_node (loop 3)   1 outstanding error(s); ALL

Resume:       output\resume_senior-platform-engineer-usa-remote-exam_20260730.docx
Cover letter: output\cover_letter_senior-platform-engineer-usa-remote-exam_20260730.docx
Keyword density: 0.26
Loop count: 4

⚠  THIS DRAFT DID NOT PASS VALIDATION — 1 outstanding issue(s) after 4 pass(es):
   [SECTION:resume] [LAYER:B1] Keyword density 0.26 < 0.80. Missing high-weight terms: Senior Platform Engineer, GenAI, Microsoft ecosystem, M365, Power Platform, large language models (LLMs), technical product owner, Anthropic, scalable, governed solutions, roadmap, EA strategies, 5 years, application and integration, technology and/or security architecture, business process design, system and security management, Bachelors Degree in Business, Computer Science
EXIT CODE: 1
```
Both `.docx` files confirmed written despite the non-zero exit. **This is a genuine, honest outcome,
not a defect** — and the real posting's actual wording makes the tension even sharper than the
earlier reconstructed text did: it literally asks for a "technical product owner for our Microsoft
ecosystem — including M365, Foundry, and Power Platform." `Power Platform` is on this candidate's own
`prohibited_claims` deny-list (`data/master_profile.json`: "Belongs to the firm's client-facing
Microsoft practice, not internal IT engineering. Not this candidate's work."), a tension the
candidate's own prior research on this role independently flagged (their own notes: "honest scope is
Teams-delivered AI services, Entra ID / Azure B2C identity, and Azure platform ownership — NOT
tenant administration and NOT Power Platform"). Confirmed directly against the generated `.docx` XML:
`power platform` and `dynamics 365` are **absent** (case-insensitive substring search, 0 hits) from
both the generated resume and cover letter. The system correctly declined to inflate keyword density
by fabricating capabilities the candidate doesn't have, exactly as spec 03/04's stated design
intends — and the lower density here (0.26 vs. the reconstructed text's 0.35) makes sense: the real
posting is denser with Microsoft-ecosystem-specific and generic-EA vocabulary the candidate
genuinely can't (or, for generic EA process language, doesn't specifically) claim.

### 7. Full real-profile / real-JD run, read by hand

The complete, corrected resume (90 paragraphs) and cover letter (13 paragraphs) were read in
full. Every employer, title, date range, dollar figure, percentage, and count traces to
`data/master_profile.json`, checked one at a time across all five work-history entries: Example
Payments Inc. (two entries, Aug 2025-Present and Dec 2021-Aug 2025), Example Consulting Group (Jan
2022-Aug 2025, 8 figures), Example Logistics Co. (Jul 2019-Dec 2021, 5 figures), Example Regional
Hospital (Jun 2018-Jul 2019, 6 figures), education (MS CS and BS CS, State University, Dec 2023 and
May 2019, honors and GPA as recorded), certification (an AI fundamentals certification, Jun 2025),
and every project (copied verbatim from `selected_projects`, so trivially exact by construction). No
prohibited term present in either document; the cover letter's every claim correctly attributed to
its real employer (no cross-role misattribution), no hedging/apologetic language, confident register
throughout. Re-verified independently (bolding scoped to `List Bullet` paragraphs, 0 violations;
`<w:tbl>` absent from both files) on this corrected artifact, not assumed carried over from the
superseded run.

*[Employer names, the school, and the individual career figures are replaced or reduced to counts
above; the number of entries, the date ranges, how many figures each entry carried, and the finding
that every one of them traced back to the profile are as observed.]*

### Static checks

- `grep -nE "add_table|add_picture|add_shape|textbox|add_section|tab_stops|WD_TAB" src/compiler.py` →
  only the module-header comment (4 lines, all documentation prose, zero real API calls).
- `grep -rn "_NUMERIC_EXPR_RE\s*=" src/` → exactly one definition (`src/nodes.py`); `compiler.py`
  imports it.
- `node specs/lint.mjs` → `specs: 6 (done 6 · not-completed 0 · parked 0)` / `lint clean`.

**This closes the 6-phase build.** All of specs 01-06 are `done`. Nothing deferred; no
backfill-ledger entry needed.
