# ResumeGraph

**A four-agent LangGraph pipeline that tailors a resume and cover letter to a job description, and refuses to ship a claim it cannot trace back to a source-of-truth document.**

Runs entirely against a local OpenAI-compatible inference server. No candidate data leaves the machine.

---

## The problem this actually solves

Every "AI resume tailor" has the same failure mode: the model writes something plausible that the candidate cannot defend. It invents a technology, inflates a metric, or moves an accomplishment from one employer to another. That is not a formatting bug. In a live interview it is the end of the conversation.

The interesting engineering question is not "can a model rewrite a resume." It obviously can. The question is **how do you build a generation pipeline where fabrication is structurally difficult rather than merely discouraged by a prompt.**

ResumeGraph answers that three ways:

1. **Immutable facts never enter the model's output schema.** Company, title, dates and location are injected in Python after the call, from the master profile. The model is never in a position to change them, so it cannot drift on them.
2. **The master profile has no write path.** `src/state.py` reads `data/master_profile.json` and there is no function anywhere in the module that writes it. The single source of truth is read-only by construction, not by convention.
3. **A validation gatekeeper runs seven independent layers over every draft**, five of them pure Python with no model in the loop, and feeds specific failures back into a bounded correction cycle.

---

## Architecture

```mermaid
flowchart TD
    START([START]) --> KE["Agent 1: keyword_extractor_node<br/>JD to weighted keyword profile + target persona"]
    KE --> RT["Agent 2: resume_tailor_node<br/>per-section map-reduce over work history"]
    RT --> CL["Agent 3: cover_letter_node<br/>prose, anti-hedging rules"]
    CL --> VN["Agent 4: validation_node<br/>7 layers, increments loop_count"]
    VN --> R{"route_after_validation"}
    R -->|"no errors"| OUT([END: compile to .docx])
    R -->|"loop_count over bound"| OUT
    R -->|"errors and under bound"| RT

    MP[("data/master_profile.json<br/>read-only, sole factual authority")] -.-> RT
    MP -.-> VN
    MP -.-> CL

    style VN fill:#7c3aed,color:#fff
    style MP fill:#1e293b,color:#fff
    style R fill:#0891b2,color:#fff
```

There is exactly **one** conditional edge in the entire graph. Everything else is a straight line. That was deliberate: a graph with one branch point has one place where control flow can be wrong, and that place is nine lines long and unit-checkable.

### The correction cycle, and why the loop counter has a single writer

```python
def route_after_validation(state) -> str:
    if not state.validation_errors:
        return "output"
    if state.loop_count > MAX_CORRECTION_LOOPS:
        return "output"
    return "correct"
```

`loop_count` is incremented by `validation_node` and by nothing else, anywhere in the codebase. That single-writer rule is what makes the retry bound **auditable** rather than emergent. If four different nodes could bump the counter, the real bound would be whatever the execution order happened to produce, and nobody could tell you what it was without tracing a run.

`validation_errors` is **replaced** on every pass, never appended. An error fixed in loop N must not still be in the feedback the model sees in loop N+1, or the model spends its correction budget re-fixing things that are already correct.

The comparison is `>` and not `>=`, on purpose. A fully exhausted run performs four validation passes (one initial plus three corrections) and ends at `loop_count == 4`.

### Section-scoped correction

Validation errors are emitted with a structured tag: `[SECTION:experience:2] [LAYER:A2] <message>`. `resume_tailor_node` parses those tags and regenerates **only the sections that failed**, reusing the prior output verbatim for everything else. A bad metric in role 3 does not cost you a fresh generation of the summary, the skills block, and roles 1, 2 and 4.

Two conditions escalate to a full regeneration: an error that does not carry a `[SECTION:...]` tag at all (fail safe, not fail silent), and the reserved `[SECTION:resume]` sentinel used for whole-document findings like keyword density.

---

## The validation gatekeeper

Seven layers, all of which run on every pass with no short-circuiting, so one correction round sees every outstanding problem at once.

```mermaid
flowchart LR
    D["Draft resume<br/>+ cover letter"] --> A1["A1 Tool guardrail<br/>unsourced proper nouns"]
    D --> A2["A2 Metric guardrail<br/>unsourced numbers"]
    D --> A3["A3 Layout / ATS<br/>tabs, pipes, box chars"]
    D --> A4["A4 Fact passthrough<br/>byte-identity vs profile"]
    D --> A5["A5 Prohibited claims<br/>candidate deny-list"]
    D --> B1["B1 Keyword density<br/>80 percent of hard keywords"]
    D --> B23["B2/B3 Tone scan<br/>hedging and enthusiasm"]
    A1 --> E["tagged error list"]
    A2 --> E
    A3 --> E
    A4 --> E
    A5 --> E
    B1 --> E
    B23 --> E

    style A1 fill:#7c3aed,color:#fff
    style A2 fill:#7c3aed,color:#fff
```

| Layer | Model in the loop? | What it enforces |
|---|---|---|
| **A1** Tool guardrail | No | Every capitalized, acronym-shaped or digit-bearing token in the output must be consumable from an allowlist built from the profile's authorized skills, certification titles, and the raw source prose of that specific entry. Anything left over is a suspected fabrication. |
| **A2** Metric guardrail | No | Every numeric expression in a bullet must appear byte-identical in **that same work-history entry's** `core_metrics` or raw bullets. Scoped per entry, so a real metric from role 1 leaking into role 2 still fails. Calendar years, version and model identifiers, and clearance tiers are excluded by dedicated recognizers rather than by a blanket "ignore numbers" rule. |
| **A3** Layout and ATS | No | Rejects tab characters, box-drawing characters, double spaces, markdown table pipes, and embedded newlines. These are the things that turn a "single column" resume into a two-column mess at parse time. |
| **A4** Fact passthrough | No | Re-asserts byte-identity between the tailored output and the master profile for company, title, dates, location, contact block, education and certifications. Belt and suspenders on top of the schema-level protection. |
| **A5** Prohibited claims | No | A candidate-authored deny-list. Word-boundary matched across the resume **and** the cover letter. The error message quotes the candidate's own stated rule for why that term is off limits. |
| **B1** Keyword density | No | At least 80 percent of the hard keywords from the JD must appear in the resume text. Soft keywords are informational and do not gate. Pure arithmetic. |
| **B2/B3** Tone scan | Yes | Seven hardcoded regex phrases ("while I don't have", "I believe I could", "somewhat familiar with") plus a structured-output call asking the model to return verbatim defensive or enthusiasm-as-substitute sentences from the cover letter. Conventional closings are explicitly exempted. |

**Five of seven layers never call a model.** That is the design point. A validator that asks an LLM "is this hallucinated?" is asking the fox about the henhouse. Grounding checks that can be expressed as set membership and substring containment should be expressed that way, and the model should only be used for the one job it is actually better at, which is judging tone.

---

## Document assembly and the ATS constraint

`src/compiler.py` produces `.docx` via `python-docx`. Its most important property is what it **cannot** do:

> There is no code path in this file capable of emitting a table, a column, a text box, a tab-aligned pair, or an image.

`add_table`, `add_picture`, `add_section` and the tab-stop APIs are never imported. Dates go on their own paragraph line beneath the title rather than right-aligned against it, because a tab-aligned title-and-date row is the single most common way a resume that looks single-column is actually two columns to a parser.

Page budget is enforced upstream in the tailoring node, not in the compiler: three bullets for each of the three most recent roles, one for older roles, one per project, and a hard ceiling of 25 skills. Structural truncation in Python, applied regardless of what the model returned.

Numeric expressions get bolded in the output using the **same regex the validator uses**, so the compiler can never emphasize a number the validator did not verify.

---

## Running it

```bash
python -m venv .venv && .venv/Scripts/activate    # or source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                              # point LLM_BASE_URL at your server
cp data/master_profile.example.json data/master_profile.json
cp jds/target_jd.example.txt jds/target_jd.txt

python main.py
```

Outputs land in `output/` as `resume_<jd-slug>_<date>.docx` and `cover_letter_<jd-slug>_<date>.docx`.

### Configuration

| Variable | Purpose | Example |
|---|---|---|
| `LLM_BASE_URL` | Any OpenAI-compatible chat-completions endpoint | `http://localhost:8181/v1` |
| `LLM_API_KEY` | Required by the client, ignored by a local server | `local-cluster` |
| `LLM_MODEL` | Model tag | `qwen3.6-27b` |
| `LLM_REQUEST_TIMEOUT` | Per-request timeout in seconds | `300` |
| `MAX_CORRECTION_LOOPS` | Correction-cycle bound | `3` |

The reference deployment is a self-hosted 27B on a single 24 GB GPU, served by llama.cpp. Anything that speaks the OpenAI chat-completions API works, including the hosted OpenAI API. Sending a complete personal work history to a third-party endpoint is a choice worth making deliberately, which is why local is the default.

### Data

`data/master_profile.json` and `jds/target_jd.txt` are gitignored. The repo carries `.example` twins that document the shape with synthetic data.

---

## Spec-driven development

This project was built spec first. `specs/` contains eight completed specs, each with a required six-section shape and a `## Live acceptance` section recording **real observed output**, not a restatement of the acceptance criteria.

The state of a spec is its folder. `specs/lint.mjs` fails the build when a spec's frontmatter `status:` disagrees with the directory it sits in, when a spec marked `done` has no live acceptance, when a `done` spec still carries an unresolved `[NEEDS CLARIFICATION: ...]` marker, or when a spec is not linked from the index.

```bash
node specs/lint.mjs
```

The governing principle: **a spec is not done when the code is written, it is done when its live acceptance is real.**

The method is documented in full at [spec-driven-agentic-development](https://github.com/JosephSReyes/spec-driven-agentic-development).

---

## Layout

```
src/state.py      GenerationState (strict Pydantic) + master profile schema
src/nodes.py      The four agents and every validation layer
src/graph.py      StateGraph wiring, the one conditional edge, transition logging
src/compiler.py   ATS-constrained .docx assembly
main.py           CLI entry point, JD archiving, output naming
specs/            Eight completed specs and the linter that enforces their shape
```

## Stack

`langgraph` · `pydantic` (strict mode) · `langchain-openai` · `python-docx` · `python-dotenv`

## License

MIT
