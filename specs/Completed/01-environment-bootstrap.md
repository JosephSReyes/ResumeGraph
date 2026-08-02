---
spec: 1
title: Environment bootstrapping, local cluster config, and repo skeleton
status: done
---

# Spec 01 — Environment Bootstrapping & Local Inference Cluster Configuration

**Phase:** 1/6 · **Effort:** S
**Depends on:** nothing. Every other spec depends on this one.

## 1 Why now

ResumeGraph is a *local* system by design: no application text, no employment history, and no target
job description ever leaves the machine. That constraint is only real if it is established before
the first LLM call is written — a default `ChatOpenAI()` constructor silently reaches
`api.openai.com`, and a system that ships one node against the public API before the base URL is
centralized will keep doing it in every node added afterwards.

The determinism requirement has the same shape. The Zero-Hallucination Guardrail (spec 04) and the
cyclic correction loop (spec 05) both assume that re-running the same prompt with the same state
produces substantially the same output; at default temperature the correction loop would chase noise
instead of converging. `temperature=0.1` is therefore a system-wide invariant, not a per-node choice,
and it belongs in configuration that a node cannot forget to pass.

Nothing else can be built until the directory skeleton exists, so this phase also lays down the
empty package structure the remaining five specs fill in.

## 2 What

1. A clean Python virtual environment with the four runtime packages pinned in `requirements.txt`.
2. A `.gitignore` that keeps the venv, caches, generated documents, and — importantly — the
   candidate's real profile data and target JDs out of version control by default.
3. A `.env` file (plus a committed `.env.example`) mapping the LLM configuration to the local
   cluster node at `http://localhost:8182/v1`.
4. The full directory skeleton from the architecture spec, with empty-but-importable module files
   and committed example data so the tree is navigable before any logic exists.
5. A single connectivity smoke check proving the cluster answers before Phase 3 starts writing
   prompts against it.

### OUT of scope (load-bearing — do not silently expand)

- **Any node, graph, state, or prompt logic.** The module files created here are stubs with a
  docstring and nothing else. Phases 2-6 own their contents. A stub that "just gets started" on the
  next phase's work is a phase-ordering violation.
- **Provisioning, launching, or health-managing the inference cluster.** The cluster at
  `localhost:8182` is assumed to be running and is operated outside this repo. This spec reads its
  address from config and verifies reachability; it never starts, restarts, or configures it.
- **Model selection logic or fallback to a remote provider.** There is one model endpoint. A silent
  fallback to a hosted API would break the locality guarantee that is the point of the system, so
  failure to reach the cluster is a loud, fatal error everywhere in this system, never a downgrade.
- **Docker, CI, packaging, or an installable distribution.** This is a local single-user tool run
  from its own directory.
- **Committing the candidate's real `master_profile.json` or real JDs.** The repo carries redacted
  examples only; the real files are gitignored.

## 3 Design

### Directory skeleton

```
ResumeGraph/
├── .env                      # gitignored — real config
├── .env.example              # committed — same keys, placeholder values
├── .gitignore
├── requirements.txt
├── main.py                   # stub (spec 06)
├── data/
│   ├── master_profile.json           # gitignored — the candidate's real data
│   └── master_profile.example.json   # committed — redacted shape reference
├── jds/
│   ├── target_jd.txt                 # gitignored — the live target
│   └── target_jd.example.txt         # committed — shape reference
├── output/                   # gitignored — generated .docx lands here
├── src/
│   ├── __init__.py
│   ├── state.py              # stub (spec 02)
│   ├── nodes.py              # stub (specs 03, 04)
│   ├── graph.py              # stub (spec 05)
│   └── compiler.py           # stub (spec 06)
└── specs/
```

`output/` is not named in the original architecture listing but is required by Phase 6; creating it
here avoids a later spec inventing a directory convention mid-flight.

### Environment configuration

`.env` (and its committed `.env.example` twin) carries exactly these keys:

**Correction (2026-07-29, owner-approved during implementation):** the design below originally
specified `localhost:8182` for chat. On the actual cluster (started by the machine's own cluster
launcher script, which lives outside this repo), `:8182` serves `nomic-embed` (embeddings only);
chat (`qwen3.6-27b`) is served on `:8181`. A LiteLLM pool also runs on `:4000` but currently has
zero registered deployments (its deployment grid is driven by an external role-matrix config that
is not populated on this machine) and cannot route chat traffic. The owner chose `:8181` direct,
see Live acceptance below.

| Key | Value | Why |
|---|---|---|
| `LLM_BASE_URL` | `http://localhost:8181/v1` | The local OpenAI-compatible cluster node (chat) |
| `LLM_MODEL` | `qwen3.6-27b` | The served model identifier |
| `LLM_API_KEY` | `local-cluster` | OpenAI-compatible clients require a non-empty key; the local server ignores its value |
| `LLM_TEMPERATURE` | `0.1` | System-wide determinism invariant |
| `LLM_REQUEST_TIMEOUT` | `120` | Seconds. A 27B local model on a long section is slow; the default client timeout is too aggressive |
| `MAX_CORRECTION_LOOPS` | `3` | The cycle bound spec 05 enforces. Config, so the bound is stated once |

`LLM_API_KEY` is in the file purely to satisfy the client constructor. It is not a secret and the
`.env.example` says so inline, so nobody later treats it as one and blocks on obtaining a real key.

### Dependencies

`requirements.txt`, pinned to the versions actually resolved at install time (not floating ranges —
a system whose correctness depends on strict instruction-following should not silently change model
client behavior on a fresh install):

```
langgraph
pydantic
langchain-openai
python-docx
python-dotenv
```

`python-dotenv` is added beyond the four packages the runbook names, because `.env` is only
configuration if something reads it. This is the one deliberate addition and it is called out here
rather than slipped in.

### Connectivity smoke check

A single throwaway command, recorded in the spec's Live acceptance rather than committed as a
script:

```bash
curl http://localhost:8182/v1/models
```

It must return the served model list including an entry matching `LLM_MODEL`. If the served
identifier differs from `Qwen3.6-27B` in any way, `.env` is corrected to match what the server
actually reports — the server is the source of truth for its own model name, and a mismatch here
surfaces as a confusing 404 in Phase 3 otherwise.

### `.gitignore`

```
.venv/
__pycache__/
*.py[cod]
.env
output/
data/master_profile.json
jds/target_jd.txt
.idea/
```

The two data lines are the load-bearing ones: the master profile is the candidate's complete
employment history and the JD may be a non-public listing.

## 4 Implementation plan

1. `python -m venv .venv` and activate it (PowerShell: `.\.venv\Scripts\Activate.ps1`).
2. `pip install langgraph pydantic langchain-openai python-docx python-dotenv`, then
   `pip freeze > requirements.txt` — or hand-write the five lines with the resolved `==` versions.
3. Write `.gitignore` exactly as above.
4. Create the directory tree; write `src/__init__.py` (empty) and the four `src/*.py` stubs, each
   containing only a module docstring naming the spec that will fill it.
5. Write `.env.example` with the six keys and placeholder-but-working values; copy it to `.env`.
6. Write `data/master_profile.example.json` — a redacted two-role example carrying every field the
   real file will use (spec 02 defines the schema; this file is the shape reference it starts from,
   so keep it deliberately minimal and expect spec 02 to extend it).
7. Write `jds/target_jd.example.txt` — one realistic pasted job listing, plain text.
8. Run the connectivity check; reconcile `LLM_MODEL` against what the server reports.
9. Confirm `python -c "import langgraph, pydantic, langchain_openai, docx, dotenv"` exits clean
   inside the activated venv.

## 5 Acceptance criteria

- [x] `python -c "import langgraph, pydantic, langchain_openai, docx, dotenv; print('ok')"` prints
  `ok` from the activated `.venv`, and `pip freeze` matches `requirements.txt`.
- [x] `curl http://localhost:8181/v1/models` (corrected chat port, see Design note above) returns a
  model list containing the exact string in `LLM_MODEL`; the response is recorded verbatim in Live
  acceptance.
- [x] A one-off `chat/completions` request to the cluster with `temperature=0.1` returns a
  completion, proving the endpoint serves generation and not just `/models`.
- [x] Every path in the directory skeleton above exists; `python -c "import src.state, src.nodes,
  src.graph, src.compiler"` imports all four stubs without error.
- [x] `.env` and `.env.example` carry the same six keys; `.env.example` has no real values and states
  inline that `LLM_API_KEY` is a placeholder the local server ignores.
- [x] `git status --porcelain` shows no `.env`, no `.venv/`, no `output/`, no
  `data/master_profile.json`, and no `jds/target_jd.txt` as untracked-but-visible files — each is
  matched by `.gitignore` (verify with `git check-ignore -v` on each path, not by eye).
- [x] The four `src/*.py` files contain a docstring and nothing else — no imports, no functions.
  `grep -c "def " src/*.py` returns 0 for each.
- [x] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance (2026-07-29)

**Endpoint correction.** The design's original `localhost:8182` assumption for chat was wrong for
this machine's actual cluster topology (started by the machine's own cluster launcher script, which
lives outside this repo and was not modified by this spec): `:8182` serves `nomic-embed`
(embeddings only), `:8181` serves `qwen3.6-27b` (chat) directly, and `:4000` runs a LiteLLM pool
that was up but had zero registered deployments (its deployment grid is driven by an external
role-matrix config that is not populated on this machine) and could not route chat traffic. Owner
chose `:8181` direct; `.env` / `.env.example` reflect this.

**`curl http://localhost:8181/v1/models`** (verbatim):
```json
{"models":[{"name":"qwen3.6-27b","model":"qwen3.6-27b","modified_at":"","size":"","digest":"","type":"model","description":"","tags":[""],"capabilities":["completion"],"parameters":"","details":{"parent_model":"","format":"gguf","family":"","families":[""],"parameter_size":"","quantization_level":""}}],"object":"list","data":[{"id":"qwen3.6-27b","aliases":["qwen3.6-27b"],"tags":[],"object":"model","created":1785367607,"owned_by":"llamacpp","meta":{"vocab_type":2,"n_vocab":248320,"n_ctx_train":262144,"n_embd":5120,"n_params":27320697856,"size":17095778304}}]}
```

**`curl http://localhost:8181/v1/chat/completions`** with `{"model":"qwen3.6-27b","temperature":0.1,"messages":[{"role":"user","content":"Reply with exactly the two words: connectivity confirmed"}]}` (verbatim, `timings` field truncated):
```json
{"choices":[{"finish_reason":"stop","index":0,"message":{"role":"assistant","content":"connectivity confirmed","reasoning_content":"..."}}],"created":1785367616,"model":"qwen3.6-27b","system_fingerprint":"b9249-3c7616b81","object":"chat.completion","usage":{"completion_tokens":204,"prompt_tokens":20,"total_tokens":224,"prompt_tokens_details":{"cached_tokens":0}},"id":"chatcmpl-CbjJFTMXe9mJqNGBcCdxsYCewQ6AIWZX"}
```
The model returned the literal content `"connectivity confirmed"`, proving the endpoint serves
generation (not just `/models`).

**Environment checks (all offline, all passed):**
- `python -c "import langgraph, pydantic, langchain_openai, docx, dotenv; print('ok')"` → `ok`
- `python -c "import src.state, src.nodes, src.graph, src.compiler"` → clean import
- `pip freeze` (filtered to the 5 direct deps) matches `requirements.txt` exactly
- `grep -c "def " src/*.py` → `0` for all five files (`__init__.py`, `state.py`, `nodes.py`,
  `graph.py`, `compiler.py`)
- `git check-ignore -v` confirmed `.env`, `.venv`, `output`, `data/master_profile.json`, and
  `jds/target_jd.txt` are each matched by a `.gitignore` rule
- `git status --porcelain` after `git init` shows only the intended committed files as untracked
  (`.env.example`, `.gitignore`, `data/` [example only], `jds/` [example only], `main.py`,
  `requirements.txt`, `specs/`, `src/`) — no real data, venv, or generated output visible
- `node specs/lint.mjs` → `lint clean`

Nothing deferred. This spec is fully proven live and offline; no backfill-ledger entry needed.
