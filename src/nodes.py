"""Analytical, tailoring, and validation nodes.

Agents 1-3 (spec 03): keyword_extractor_node, resume_tailor_node,
cover_letter_node. Agent 4 (the validation gatekeeper) is spec 04's -- this
module contains no call site for it beyond the GenerationState contract.
"""

import json
import os
import re

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from src.state import GenerationState, authorized_terms, prohibited_terms

load_dotenv()


# --------------------------------------------------------------------------
# Shared LLM client factory (spec 03 S3, "Shared client factory")
# --------------------------------------------------------------------------


def get_llm() -> ChatOpenAI:
    """Construct the one LLM client every node uses. No node builds its own
    client and no node overrides the sampling setting below -- determinism
    is a system property (spec 01's invariant), not a per-node choice.

    extra_body disables the model's reasoning/thinking trace per request
    (verified live: cuts a trivial call from ~200 completion tokens to ~5,
    and confirmed to work through with_structured_output too). The server's
    own launch default (see scripts/start-chat-model.ps1) preserves
    thinking; this overrides it on every call from this module.
    """
    return ChatOpenAI(
        base_url=os.environ["LLM_BASE_URL"],
        api_key=os.environ["LLM_API_KEY"],
        model=os.environ["LLM_MODEL"],
        temperature=0.1,
        timeout=float(os.environ["LLM_REQUEST_TIMEOUT"]),
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )


# --------------------------------------------------------------------------
# Structured-output response models (request/response shapes local to this
# module -- not part of GenerationState or MasterProfile).
# --------------------------------------------------------------------------


class TermWeight(BaseModel):
    term: str
    weight: float


class PriorityRatio(BaseModel):
    hard: float
    soft: float


class KeywordExtractionResponse(BaseModel):
    """Agent 1's raw output. keyword_profile (spec 02) is built from this
    dict in Python; extracted_keywords is DERIVED from keyword_profile, never
    asked for directly -- see _derive_extracted_keywords below."""

    hard_keywords: list[TermWeight]
    soft_keywords: list[TermWeight]
    persona: str
    priority_ratio: PriorityRatio


class SectionBullets(BaseModel):
    """Agent 2's per-experience-entry map-call response. No slot for
    company/title/start_date/end_date/location -- those are injected by the
    reduce step from state.master_experiences and never round-tripped
    through the model (spec 03 S3, "immutable set -- injected, not
    requested")."""

    bullets: list[str]


class SummaryResponse(BaseModel):
    summary: str


class SkillsResponse(BaseModel):
    skills: list[str]


# --------------------------------------------------------------------------
# Agent 1 -- keyword_extractor_node (spec 03 S3, "Agent 1")
# --------------------------------------------------------------------------

KEYWORD_EXTRACTOR_SYSTEM_PROMPT = """\
You are Agent 1, the Target Profiler for a resume-tailoring system.

Given a target job description, extract:
1. hard_keywords -- technical/domain terms (technologies, tools,
   certifications, methodologies, quantified requirements).
2. soft_keywords -- interpersonal/behavioral terms and phrases (e.g.
   "cross-functional", "mentorship", "ownership").
3. A weight in [0.0, 1.0] for every term, reflecting JD emphasis:
   repetition, placement in a "required" vs "nice to have" section, and
   appearance in the job title carry more weight.
4. persona -- one paragraph describing who this employer is actually
   hiring, in their own vocabulary from the JD.
5. priority_ratio -- your estimate of how much of a tailored resume's
   limited space should skew toward hard/technical vocabulary versus
   soft/domain language for this specific role, as {"hard": x, "soft": y}
   with x + y == 1.0.

STRICT extraction rule, because an ATS matches strings, not meaning: every
`term` value you return MUST be an EXACT, VERBATIM, case-insensitive
substring copied from the JD text -- the same characters in the same order,
with no words added, removed, reordered, combined, or swapped for a
synonym. One term = one exact phrase copied from one place in the JD.

- Correct: JD says "5+ years of backend engineering experience" -> extract
  "5+ years of backend engineering experience" (or a shorter exact
  substring of it, e.g. "backend engineering experience"), not a paraphrase
  that drops or reorders a word.
- Correct: JD says "Lead and operate..." and separately "leading technical
  migrations" -> these are two DIFFERENT exact substrings ("Lead", "leading
  technical migrations"); pick ONE that actually appears where you want to
  represent that concept. Never join two forms with "/" into one term (e.g.
  never return "lead / leading" or "own / ownership") -- that string does
  not appear in the JD, so return only whichever single exact form does.
- Wrong: inventing "regulated industry" when the JD text is "a regulated or
  compliance-heavy industry" -- that exact three-word phrase never appears.
  Extract "regulated" and "compliance-heavy industry" as two separate terms
  instead, since those substrings genuinely appear.

Before returning a term, re-read the JD and confirm that exact string is
present in it. If you cannot point to where it appears verbatim, drop it or
shorten it until you can.

Do not invent facts about any candidate -- you have not been shown one.
Do not include any term from a "prohibited" or "denied" list; none is given
to you here because you have no candidate context yet.
"""


def _derive_extracted_keywords(keyword_profile: dict) -> list[str]:
    """Flatten hard_keywords + soft_keywords into a single descending-weight
    term list, deduped by lowercased term (keeping the higher weight and the
    first-seen original casing). This is the ONLY place extracted_keywords
    is computed -- Agent 1 is never asked for the flat list directly (spec
    02/03 contract)."""
    combined: dict[str, tuple[str, float]] = {}
    for tw in keyword_profile["hard_keywords"] + keyword_profile["soft_keywords"]:
        key = tw["term"].strip().lower()
        weight = tw["weight"]
        if key not in combined or weight > combined[key][1]:
            combined[key] = (tw["term"].strip(), weight)
    ordered = sorted(combined.values(), key=lambda pair: -pair[1])
    return [term for term, _ in ordered]


def keyword_extractor_node(state: GenerationState) -> dict:
    """Agent 1 -- one call, extracts keyword_profile + persona; derives
    extracted_keywords in Python (spec 03 S3)."""
    llm = get_llm().with_structured_output(KeywordExtractionResponse, method="json_schema")
    human_prompt = f"Target job description:\n\n{state.target_job_description}"
    result = llm.invoke(
        [("system", KEYWORD_EXTRACTOR_SYSTEM_PROMPT), ("human", human_prompt)]
    )

    keyword_profile = {
        "hard_keywords": [tw.model_dump() for tw in result.hard_keywords],
        "soft_keywords": [tw.model_dump() for tw in result.soft_keywords],
        "priority_ratio": result.priority_ratio.model_dump(),
    }
    extracted_keywords = _derive_extracted_keywords(keyword_profile)

    return {
        "keyword_profile": keyword_profile,
        "extracted_keywords": extracted_keywords,
        "target_persona": result.persona,
    }


# --------------------------------------------------------------------------
# Agent 2 -- resume_tailor_node, sectioned map-reduce (spec 03 S3, "Agent 2")
# --------------------------------------------------------------------------

_RESUME_TAILOR_BASE_PROMPT = """\
You are Agent 2, the Resume Tailor. You rewrite one section of a resume at a
time so that a correction pass never has to touch sections that already
passed review.

Rewrite instruction: replace task description with outcome. Lead with an
active engineering verb, carry a business metric where the source material
has one, and prefer the target JD's vocabulary where the source material's
synonym means the same thing.

You may re-word the sentence around a metric, but you may NOT change its
digits, units, or direction: 43% stays 43%; "roughly 40%" is a violation.
You may NOT derive or compute a new number from one you are given either --
if a role had "3 co-founders" total, never write "2 other co-founders"; that
"2" is a computed number that appears nowhere in the source, which is just
as much a fabrication as an invented number. Quote the value you were given,
or omit the point -- never do arithmetic on it.
You may re-order, group, or omit items from an authorized list you are
given, but you may NOT introduce an item that is absent from it.

Bullets carry the metric inline as plain text -- do not use markdown
emphasis (no **bold**); that is a document-formatting concern handled
downstream, and literal ** characters would print in the final document.
Use plain ASCII punctuation only: straight quotes ('), straight double
quotes ("), and hyphens (-). Never use typographic "smart" quotes, curly
apostrophes, or em-dashes -- those characters have caused irrecoverable
encoding corruption in this pipeline.

You must not add any tool, metric, employer, date, title, or credential
that is not present in the source material you are given. You must not use
any term on the prohibited-terms list you are given, even if the target
persona or keyword profile would make it tempting to bridge to one -- state
the honest adjacent framing from that term's rule text instead, or omit the
point entirely.
"""

RESUME_TAILOR_IMMUTABLE_FIELDS_SENTENCE = """\

Company, title, start date, end date, and location are handled entirely
outside your response and are not part of your output schema. They are
shown to you only as read-only context so you understand the role and era
you are describing -- do not attempt to restate, infer, or alter them.
"""

RESUME_TAILOR_SYSTEM_PROMPT = _RESUME_TAILOR_BASE_PROMPT + RESUME_TAILOR_IMMUTABLE_FIELDS_SENTENCE


def _deny_list_text(profile: dict) -> str:
    """Shared by every writer prompt (Agents 2 and 3) -- the profile's
    prohibited_claims deny-list as a hard prohibition, alongside the rule
    text naming the honest adjacent framing (spec 03 S2, OUT-of-scope note
    on prohibited_claims)."""
    prohibited = prohibited_terms(profile)
    return "\n".join(f"- {term}: {rule}" for term, rule in sorted(prohibited.items()))


def _correction_note(error_texts: list[str] | None) -> str:
    if not error_texts:
        return ""
    return (
        "\n\nCORRECTION PASS. Fix exactly this, change nothing else:\n"
        + "\n".join(f"- {e}" for e in error_texts)
    )


# Spec 07 -- resume curation & page-budget enforcement. A resume is a
# curated marketing document, not a database backup: rendering every
# bullet/project/skill in the master profile produced a real 7-page
# document. These constants are recency-based, not employer-name-based, so
# the ceiling keeps applying correctly after the candidate's next job (the
# 3 most recent work_history entries, by list order, get the higher
# ceiling; older entries get the lower one) -- a deliberate generalization
# over the literal request that motivated this spec.
_RECENT_ROLE_COUNT = 3
_RECENT_ROLE_BULLET_CEILING = 3
_OLDER_ROLE_BULLET_CEILING = 1
_PROJECT_SELECTION_COUNT = 2
_PROJECT_BULLET_CEILING = 1
_SKILLS_TARGET_MAX = 25


def _bullet_ceiling_for_index(i: int) -> int:
    return _RECENT_ROLE_BULLET_CEILING if i < _RECENT_ROLE_COUNT else _OLDER_ROLE_BULLET_CEILING


def _score_project_relevance(project: dict, keyword_profile: dict) -> float:
    """Deterministic relevance score -- sum of hard/soft keyword weights
    whose term appears as a case-insensitive substring in this project's
    title + bullet_points text. No LLM call: this is a mechanical ranking,
    not a judgment call (spec 07's "Python for mechanical decisions"
    rationale)."""
    text = (project["title"] + " " + " ".join(project["bullet_points"])).lower()
    score = 0.0
    for tw in keyword_profile["hard_keywords"] + keyword_profile["soft_keywords"]:
        if tw["term"].strip().lower() in text:
            score += tw["weight"]
    return score


def _select_top_projects(profile: dict, keyword_profile: dict, n: int) -> list[dict]:
    """Top-n selected_projects by _score_project_relevance, ties broken by
    original profile order (earlier-listed project wins) -- deterministic
    and re-derivable from keyword_profile alone."""
    projects = profile["selected_projects"]
    ranked = sorted(
        enumerate(projects),
        key=lambda pair: (-_score_project_relevance(pair[1], keyword_profile), pair[0]),
    )
    top = [project for _, project in ranked[:n]]
    # Cap bullets-per-project, keeping each project's own listed order (the
    # candidate's own priority ordering) -- still verbatim, never rewritten.
    return [
        {**project, "bullet_points": project["bullet_points"][:_PROJECT_BULLET_CEILING]}
        for project in top
    ]


def _tailor_bullets_for_entry(
    entry: dict,
    profile: dict,
    keyword_profile: dict,
    persona: str,
    error_texts: list[str] | None,
    ceiling: int,
    system_prompt: str = RESUME_TAILOR_SYSTEM_PROMPT,
) -> list[str]:
    llm = get_llm().with_structured_output(SectionBullets, method="json_schema")
    human_prompt = (
        "Role context (read-only; not part of your output):\n"
        f"Company: {entry['company']}\nTitle: {entry['role_title']}\n"
        f"Location: {entry['location']}\n"
        f"Dates: {entry['start_date']} - {entry['end_date']}\n\n"
        f"Select and rewrite only the {ceiling} HIGHEST-IMPACT bullets from the master list "
        "below -- prioritize ones carrying a business metric and matching the target "
        "persona/keyword profile. Drop the rest entirely; do not merge or summarize dropped "
        "bullets into a kept one, and do not pad with a lower-impact bullet just to reach "
        f"{ceiling} if fewer are genuinely strong.\n\n"
        "Master bullet points for this role (source of truth for facts):\n"
        + "\n".join(f"- {b}" for b in entry["bullet_points_raw"])
        + f"\n\nMetrics available for this role: {json.dumps(entry['core_metrics'])}\n\n"
        f"Target persona: {persona}\n"
        f"Keyword profile: {json.dumps(keyword_profile)}\n\n"
        f"Prohibited terms -- never use these, even if the persona or "
        f"keyword profile makes it tempting:\n{_deny_list_text(profile)}"
        + _correction_note(error_texts)
    )
    result = llm.invoke([("system", system_prompt), ("human", human_prompt)])
    # Strip a literal leading list-marker artifact ("- ", "* ", "• ") the
    # model sometimes bakes into the string -- the compiler (spec 06) owns
    # bullet rendering and a baked-in marker would double up visually.
    bullets = [b.lstrip("-*• ").strip() for b in result.bullets]
    # Defensive structural backstop (spec 07): the prompt is the mechanism,
    # this cap is the backstop if the model over-returns. Keeps the
    # model's own priority order rather than re-sorting.
    return bullets[:ceiling]


def _tailor_summary(
    profile: dict,
    keyword_profile: dict,
    persona: str,
    error_texts: list[str] | None,
    system_prompt: str = RESUME_TAILOR_SYSTEM_PROMPT,
) -> str:
    llm = get_llm().with_structured_output(SummaryResponse, method="json_schema")
    human_prompt = (
        "Master professional summary (source of truth for facts):\n"
        f"{profile['professional_summary']}\n\n"
        "Write the tailored summary as ONE flowing paragraph, matching the "
        "master summary's style -- not a bulleted or dashed list.\n\n"
        f"Target persona: {persona}\n"
        f"Keyword profile: {json.dumps(keyword_profile)}\n\n"
        f"Prohibited terms -- never use these, even if the persona or "
        f"keyword profile makes it tempting:\n{_deny_list_text(profile)}"
        + _correction_note(error_texts)
    )
    result = llm.invoke([("system", system_prompt), ("human", human_prompt)])
    return result.summary


def _tailor_skills(
    profile: dict,
    keyword_profile: dict,
    persona: str,
    error_texts: list[str] | None,
    system_prompt: str = RESUME_TAILOR_SYSTEM_PROMPT,
) -> list[str]:
    original_case_terms: list[str] = []
    seen_lower: set[str] = set()
    for terms in profile["global_immutable_skills"].values():
        for term in terms:
            key = term.strip().lower()
            if key not in seen_lower:
                seen_lower.add(key)
                original_case_terms.append(term.strip())

    llm = get_llm().with_structured_output(SkillsResponse, method="json_schema")
    human_prompt = (
        "Authorized skill list -- select and order ONLY from this exact "
        "list; do not invent, alter, abbreviate, or add any term. Select and "
        f"order the {_SKILLS_TARGET_MAX - 5}-{_SKILLS_TARGET_MAX} terms most relevant to this "
        "JD and persona, ranked highest-relevance first:\n"
        + "\n".join(f"- {t}" for t in original_case_terms)
        + f"\n\nTarget persona: {persona}\n"
        f"Keyword profile: {json.dumps(keyword_profile)}"
        + _correction_note(error_texts)
    )
    result = llm.invoke([("system", system_prompt), ("human", human_prompt)])

    # Defense-in-depth: the prompt instructs selection-only, but nothing
    # schema-enforces it (a 142-term strict enum is brittle for
    # punctuation-heavy terms like "C++"), so filter here too.
    allowed = authorized_terms(profile)
    filtered = [s for s in result.skills if s.strip().lower() in allowed]
    # Spec 07 backstop: truncate to the target max *after* the
    # authorization filter, keeping the model's own priority order, so the
    # cap never keeps an unauthorized term over a dropped authorized one.
    return filtered[:_SKILLS_TARGET_MAX]


_SECTION_ERROR_RE = re.compile(r"^\[SECTION:(?P<id>[^\]]+)\]\s*(?P<msg>.*)$")


def _section_id_for_index(i: int) -> str:
    """The tailor's re-runnable section IDs (spec 03 owns this convention;
    spec 04's [SECTION:...] validation-error tags must match it). Uses ':'
    rather than '[i]' deliberately -- a literal ']' inside the ID would
    collide with the [SECTION:<id>] tag's own closing bracket and truncate
    during parsing (caught live: see spec's Live acceptance)."""
    return f"experience:{i}"


def _parse_validation_errors(validation_errors: list[str]) -> tuple[dict[str, list[str]], bool]:
    """Returns (errors_by_section, rerun_everything). An entry that doesn't
    match the [SECTION:<id>] <message> convention forces a full rerun rather
    than being silently dropped -- an unparsable error is not the same as no
    error. "resume" is a reserved whole-document sentinel (spec 04's B1
    keyword-density finding is a whole-resume property, not attributable to
    one section) and also forces a full rerun -- without this, a
    well-formed [SECTION:resume] tag would parse fine but match none of the
    per-section branches below and be silently dropped, never triggering a
    regeneration (found live while implementing spec 04)."""
    by_section: dict[str, list[str]] = {}
    rerun_all = False
    for err in validation_errors:
        m = _SECTION_ERROR_RE.match(err)
        if not m:
            rerun_all = True
            continue
        section_id = m.group("id")
        if section_id == "resume":
            rerun_all = True
        by_section.setdefault(section_id, []).append(m.group("msg"))
    return by_section, rerun_all


def resume_tailor_node(state: GenerationState) -> dict:
    """Agent 2 -- sectioned map-reduce resume tailor (spec 03 S3).

    Immutable fields (company/title/start_date/end_date/location) are
    injected here, from state.master_experiences, and never merged from a
    model response -- the reduce step below builds each experience entry
    from the master entry's own dict plus the returned bullets only.
    """
    profile = state.master_experiences
    keyword_profile = state.keyword_profile
    persona = state.target_persona

    is_correction = bool(state.validation_errors)
    errors_by_section, rerun_all = (
        _parse_validation_errors(state.validation_errors) if is_correction else ({}, False)
    )
    prior = state.tailored_resume_json if is_correction else {}
    prior_experience = prior.get("experience", [])

    experience = []
    for i, entry in enumerate(profile["work_history"]):
        section_id = _section_id_for_index(i)
        needs_run = (not is_correction) or rerun_all or (section_id in errors_by_section)
        if needs_run:
            bullets = _tailor_bullets_for_entry(
                entry,
                profile,
                keyword_profile,
                persona,
                errors_by_section.get(section_id),
                _bullet_ceiling_for_index(i),
            )
        else:
            bullets = prior_experience[i]["bullets"]
        experience.append(
            {
                "company": entry["company"],
                "title": entry["role_title"],
                "start_date": entry["start_date"],
                "end_date": entry["end_date"],
                "location": entry["location"],
                "bullets": bullets,
            }
        )

    needs_summary = (not is_correction) or rerun_all or ("summary" in errors_by_section)
    if needs_summary:
        summary = _tailor_summary(
            profile, keyword_profile, persona, errors_by_section.get("summary")
        )
    else:
        summary = prior.get("summary", "")

    needs_skills = (not is_correction) or rerun_all or ("skills" in errors_by_section)
    if needs_skills:
        skills = _tailor_skills(
            profile, keyword_profile, persona, errors_by_section.get("skills")
        )
    else:
        skills = prior.get("skills", [])

    tailored_resume_json = {
        "contact": profile["metadata"],
        "summary": summary,
        "experience": experience,
        "education": profile["education_and_certifications"]["degrees"],
        "certifications": profile["education_and_certifications"]["certifications"],
        "skills": skills,
        # Spec 07: top _PROJECT_SELECTION_COUNT projects by deterministic
        # keyword-relevance score, not all of selected_projects verbatim --
        # projects kept are still copied verbatim, only which ones is chosen.
        "projects": _select_top_projects(profile, keyword_profile, _PROJECT_SELECTION_COUNT),
    }
    return {"tailored_resume_json": tailored_resume_json}


# --------------------------------------------------------------------------
# Agent 3 -- cover_letter_node (spec 03 S3, "Agent 3")
# --------------------------------------------------------------------------

COVER_LETTER_SYSTEM_PROMPT = """\
You are Agent 3, the Cover Letter Writer. Write one page, confident
register, that reads the tailored resume so the letter and the resume tell
the same story with different sentences.

Never do any of the following:
- Acknowledge a missing requirement, absent years of experience, or
  unlisted language/tool ("While I don't have direct experience in X...",
  "Although my background is primarily in...").
- Hedge a qualifier on the candidate's own claims ("I believe I could",
  "I feel I would be a good fit", "somewhat familiar with").
- Pre-emptively explain a career gap, a pivot, or a title mismatch. Silence
  on a topic is legitimate; volunteering a rejection reason is not.
- Substitute enthusiasm for evidence ("I would be thrilled", "passionate
  about") in place of a concrete claim.

Instead: state what the candidate HAS done, with the number, and let the
reader draw the comparison. Every claim must be traceable to the source
material you are given, AND attributed to the correct employer/period it
actually came from -- when you draw a fact from one role's bullet points,
keep it in that role's part of the narrative; do not blend a fact from one
employer's history into a sentence about a different employer. Never use
any term on the prohibited-terms list you are given, even if the JD
explicitly asks for it -- state the honest adjacent framing from that
term's rule text instead, or omit the point.

Use plain ASCII punctuation only: straight quotes ('), straight double
quotes ("), and hyphens (-). Never use typographic "smart" quotes, curly
apostrophes, or em-dashes -- those characters have caused irrecoverable
encoding corruption in this pipeline.
"""


def cover_letter_node(state: GenerationState) -> dict:
    """Agent 3 -- one call, plain-text cover letter (spec 03 S3)."""
    profile = state.master_experiences
    human_prompt = (
        f"Target job description:\n{state.target_job_description}\n\n"
        f"Target persona (who this employer is actually hiring): {state.target_persona}\n"
        f"Keyword profile: {json.dumps(state.keyword_profile)}\n\n"
        f"Candidate's full master record (source of truth for every fact):\n"
        f"{json.dumps(profile)}\n\n"
        "Tailored resume (for narrative consistency -- same story, different sentences):\n"
        f"{json.dumps(state.tailored_resume_json)}\n\n"
        f"Prohibited terms -- never use these, even if the JD asks for "
        f"them:\n{_deny_list_text(profile)}"
        + _correction_note(state.validation_errors)
    )
    llm = get_llm()
    result = llm.invoke([("system", COVER_LETTER_SYSTEM_PROMPT), ("human", human_prompt)])
    return {"tailored_cover_letter": result.content}


# --------------------------------------------------------------------------
# Agent 4 -- validation_node, three-layer gatekeeper (spec 04)
# --------------------------------------------------------------------------


def _format_error(section: str, layer: str, message: str) -> str:
    """Layer C: the routing key spec 03's correction mode consumes to
    re-run only affected sections. Must exactly match the section
    identifiers _section_id_for_index/resume_tailor_node recognize."""
    return f"[SECTION:{section}] [LAYER:{layer}] {message}"


def _resume_text_blob(tailored_resume_json: dict) -> str:
    """Every text-bearing field of the generated resume, joined -- used by
    A1 (tool scan) and B1 (keyword density). Non-string entries (a
    malformed bullet shape) are skipped here -- that's A3's job to flag."""
    parts = [tailored_resume_json.get("summary", "")]
    for entry in tailored_resume_json.get("experience", []):
        parts.extend(b for b in entry.get("bullets", []) if isinstance(b, str))
    parts.extend(s for s in tailored_resume_json.get("skills", []) if isinstance(s, str))
    return "\n".join(p for p in parts if isinstance(p, str))


# ---- Layer A1 -- Zero-Hallucination Tool Guardrail -----------------------

COMMON_WORDS = frozenset(
    {
        # Ordinary English verbs/nouns that survive the shape heuristics
        # below because they're capitalized mid-sentence (e.g. after a
        # semicolon) in otherwise-clean generated text. NEVER add a
        # technology/tool name here -- see the disjointness check in
        # validation_node's calibration (spec 04 Live acceptance).
        "built", "led", "architected", "architecture", "scale", "scaled",
        "designed", "engineered", "developed", "delivered", "drove",
        "shipped", "owned", "operated", "maintained", "automated",
        "founded", "directed", "consulted", "reviewed", "authored",
        "introduced", "migrated", "supported", "administered", "managed",
        # Ordinary business/operations vocabulary, not a technology name --
        # "SLA(s)" (Service Level Agreement) is a generic concept the model
        # can legitimately introduce (e.g. echoing JD phrasing) without
        # inventing a tool or claiming a fact absent from the profile.
        "sla", "slas",
    }
)


def _build_a1_allowlist(profile: dict) -> set[str]:
    """authorized_terms(profile) + every certifications[].title, PLUS the
    parenthetical acronym of any authorized term shaped "Full Name
    (ACRONYM)" (spec 04 S3, A1) -- so "RAG" alone is authorized because
    "Retrieval-Augmented Generation (RAG)" is; without this, the profile's
    own vocabulary used in its own abbreviated form would falsely trip the
    guardrail."""
    terms = authorized_terms(profile)
    for cert in profile["education_and_certifications"]["certifications"]:
        terms.add(re.sub(r"\s+", " ", cert["title"].strip().lower()))
    acronyms = set()
    for t in terms:
        m = re.search(r"\(([a-z0-9]+)\)$", t)
        if m:
            acronyms.add(m.group(1))
    return terms | acronyms


def _consume_spans(text: str, terms: set[str]) -> str:
    """Replace every occurrence of any term with same-length spaces (so
    character positions in the remainder are undisturbed) -- "consume
    authorized spans first" (spec 04 S3, A1), longest terms first so a
    multi-word term consumes before a shorter one that is its substring.

    A plain \\b on both sides of the whole alternation breaks for terms
    that start/end in punctuation (".NET Core", "... (MCP)") -- \\b needs a
    word-char/non-word-char transition, and there is none between two
    non-word characters (or string start/end and a non-word character), so
    those terms silently failed to consume at all (caught live: this is
    exactly why ".NET Core" left "NET"/"Core" as false-positive residue).
    Each term gets its own boundary only on the side that is actually a
    word character.
    """
    if not terms:
        return text
    by_length = sorted(terms, key=len, reverse=True)
    alternatives = []
    for t in by_length:
        left = r"\b" if t[0].isalnum() else ""
        right = r"\b" if t[-1].isalnum() else ""
        alternatives.append(f"{left}{re.escape(t)}{right}")
    pattern = re.compile("|".join(alternatives), re.IGNORECASE)
    return pattern.sub(lambda m: " " * len(m.group()), text)


def _source_consumption_terms(source_text: str) -> set[str]:
    """Anything already verbatim in a specific entry's own master prose
    cannot be a hallucination -- it's literally copied source content, just
    not a declared "skill" (spec 04 S3 doesn't name this explicitly, but it
    is required to get real generated output to 0 false positives -- see
    spec 04 Live acceptance calibration). Trailing sentence punctuation is
    stripped and a simple plural ("API" -> "APIs") is tolerated."""
    raw_words = re.findall(r"[A-Za-z][A-Za-z0-9./#+-]*", source_text)
    terms = {re.sub(r"[.,;:]+$", "", w) for w in raw_words if len(w) > 1}
    terms |= {t + "s" for t in terms}
    words = source_text.split()
    for n in (2, 3, 4):
        for i in range(len(words) - n + 1):
            phrase = re.sub(r"^[^\w]+|[^\w]+$", "", " ".join(words[i : i + n]))
            if phrase:
                terms.add(phrase)
    return terms


_TOOL_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[./#+-][A-Za-z0-9]+)*")


def _find_unauthorized_tokens(text: str, extra_source_text: str) -> list[str]:
    """Consume-then-heuristic (spec 04 S3, A1 steps 1-3): global allowlist,
    then this section's own source text, then flag whatever's left that is
    capitalized mid-sentence or digit/acronym-punctuation shaped, skipping
    COMMON_WORDS."""
    residual = text
    if extra_source_text:
        residual = _consume_spans(residual, _source_consumption_terms(extra_source_text))

    sentence_starts = {0}
    for m in re.finditer(r"[.!?]\s+", text):
        sentence_starts.add(m.end())

    findings = []
    for m in _TOOL_TOKEN_RE.finditer(residual):
        token = m.group()
        stripped = token.strip(".,;:")
        if not stripped or stripped.lower() in COMMON_WORDS:
            continue
        is_sentence_initial = m.start() in sentence_starts
        has_digit = bool(re.search(r"\d", stripped))
        has_acronym_punct = bool(re.search(r"[./]", stripped)) and bool(re.search(r"[A-Z]{2}", stripped))
        is_capitalized = stripped[0].isupper()
        if has_digit or has_acronym_punct:
            findings.append(stripped)
        elif is_capitalized and not is_sentence_initial:
            findings.append(stripped)
    return findings


def _a1_tool_guardrail(resume: dict, profile: dict) -> list[str]:
    allowlist = _build_a1_allowlist(profile)
    errors = []

    summary_after_global = _consume_spans(resume.get("summary", ""), allowlist)
    for token in _find_unauthorized_tokens(summary_after_global, profile.get("professional_summary", "")):
        errors.append(_format_error("summary", "A1", f'Tool/technology "{token}" not present in master profile.'))

    for i, entry in enumerate(resume.get("experience", [])):
        master_entry = profile["work_history"][i]
        extra_source = " ".join(master_entry["bullet_points_raw"])
        for bullet in entry.get("bullets", []):
            if not isinstance(bullet, str):
                continue  # A3's job to flag a malformed bullet shape
            after_global = _consume_spans(bullet, allowlist)
            for token in _find_unauthorized_tokens(after_global, extra_source):
                errors.append(
                    _format_error(
                        f"experience:{i}",
                        "A1",
                        f'Tool/technology "{token}" not present in master profile. '
                        f"Remove it or the candidate must add it to data/master_profile.json.",
                    )
                )

    for skill in resume.get("skills", []):
        after_global = _consume_spans(skill, allowlist)
        for token in _find_unauthorized_tokens(after_global, ""):
            errors.append(_format_error("skills", "A1", f'Tool/technology "{token}" not present in master profile.'))

    return errors


# ---- Layer A2 -- Zero-Hallucination Metric Guardrail ---------------------

_NUM_GROUPED = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"
_NUM_PLAIN = r"\d+(?:\.\d+)?"
_NUMERIC_EXPR_RE = re.compile(
    rf"\$?(?:{_NUM_GROUPED}|{_NUM_PLAIN})(?:-[A-Za-z0-9]+|[%+x])?",
    re.IGNORECASE,
)

# A2 exclusion filters, skip rules not pass rules -- an excluded numeral is
# removed from consideration, never marked verified (spec 04 S3, A2).
_TEMPORAL_CONTEXT_WORDS = frozenset(
    {"in", "since", "through", "and", "to", "during", "circa", "around", "of"}
)
_C_TIER_SET = frozenset({"C1", "C2", "C3", "C4"})


def _is_calendar_year(text: str, match: re.Match, authorized: set[str]) -> bool:
    """Filter 2: a standalone 4-digit integer in 1900-2100 -- "across 2025
    and 2026" is a date, not a claim about magnitude. A number carrying a
    unit/symbol ($5,700, 2000+) already fails the bare \\d{4} shape and
    stays in scope; one followed/preceded by an ordinary noun ("2026
    servers") is not a date either and must stay in scope, so the immediate
    neighbor words are checked against a small temporal-context set rather
    than assuming any 4-digit number in range is automatically a year."""
    val = match.group()
    if not re.fullmatch(r"\d{4}", val):
        return False
    year = int(val)
    if not (1900 <= year <= 2100):
        return False
    start, end = match.span()
    before_words = text[:start].split()
    after_words = text[end:].split()
    prev_word = re.sub(r"[^\w]", "", before_words[-1]).lower() if before_words else ""
    next_word = re.sub(r"[^\w]", "", after_words[0]).lower() if after_words else ""
    if prev_word in _TEMPORAL_CONTEXT_WORDS or next_word in _TEMPORAL_CONTEXT_WORDS:
        return True
    return not before_words or not after_words


def _is_version_or_model_id(text: str, match: re.Match, authorized: set[str]) -> bool:
    """Filter 1: a numeral bound to a preceding technical/product token, or
    carrying a version-shaped suffix (-3B, -20B). Recognized either by (a)
    "<preceding word> <number>" being itself an authorized term verbatim
    (React + 19 == the authorized "react 19"), or (b) the preceding word
    carrying its own digit/&/- or 2+ internal uppercase letters (RTX 3090,
    GPT-OSS-20B, AT&T 5G) -- deliberately narrow so an ordinary capitalized
    sentence-initial word is never treated as a product name."""
    val = match.group()
    if re.search(r"-[A-Za-z0-9]+$", val):
        return True
    start = match.start()
    before = text[:start].rstrip()
    m = re.search(r"([A-Za-z][A-Za-z0-9+./#&-]*)$", before)
    if not m:
        return False
    preceding_original = m.group(1)
    preceding_lower = preceding_original.lower()
    if f"{preceding_lower} {val.strip().lower()}" in authorized:
        return True
    for term in authorized:
        if term.split()[-1] == preceding_lower or term == preceding_lower:
            return True
    has_shape_signal = bool(re.search(r"[0-9&-]", preceding_original)) or bool(
        re.search(r"[A-Z].*[A-Z]", preceding_original)
    )
    return has_shape_signal


def _is_c_tier(text: str, match: re.Match, authorized: set[str]) -> bool:
    """Filter 3: a lone digit bound to a leading C, only if C<digit> is in
    the explicit {C1,C2,C3,C4} set -- a naming convention, not a count.
    Written as an explicit set rather than a C\\d pattern so C9 (or a
    future C10) does not silently gain an exemption."""
    val = match.group()
    if not re.fullmatch(r"\d", val):
        return False
    start = match.start()
    if start > 0 and text[start - 1] in "Cc":
        return f"C{val}" in _C_TIER_SET
    return False


def _a2_metric_guardrail(resume: dict, profile: dict) -> list[str]:
    """Each numeric expression must appear, digits and unit identical, in
    that SAME entry's core_metrics values or bullet_points_raw -- scoped
    per entry so a real metric from role 1 appearing in role 2's bullet
    still fails (cross-role migration)."""
    allowlist = authorized_terms(profile)
    errors = []
    for i, entry in enumerate(resume.get("experience", [])):
        master_entry = profile["work_history"][i]
        source_text = " ".join(master_entry["bullet_points_raw"]) + " " + " ".join(
            master_entry["core_metrics"].values()
        )
        source_lower = source_text.lower()
        for bullet in entry.get("bullets", []):
            if not isinstance(bullet, str):
                continue  # A3's job to flag a malformed bullet shape
            for m in _NUMERIC_EXPR_RE.finditer(bullet):
                val = m.group()
                if (
                    _is_calendar_year(bullet, m, allowlist)
                    or _is_version_or_model_id(bullet, m, allowlist)
                    or _is_c_tier(bullet, m, allowlist)
                ):
                    continue
                if val.strip().lower() not in source_lower:
                    errors.append(
                        _format_error(
                            f"experience:{i}",
                            "A2",
                            f'Number "{val}" not present in this role\'s core_metrics or '
                            f"bullet_points_raw.",
                        )
                    )
    return errors


# ---- Layer A3 -- Layout / ATS structural check ---------------------------

_BOX_DRAWING_RE = re.compile(r"[─-╿]")


def _a3_layout_check(resume: dict) -> list[str]:
    """Assert the generated JSON is flat and linear -- no nested list/dict
    where a string belongs; no tab, box-drawing char, column-alignment
    whitespace, markdown table pipe, or embedded newline in a bullet. Each
    is a way column structure could sneak into a single-column document."""
    errors = []
    for i, entry in enumerate(resume.get("experience", [])):
        bullets = entry.get("bullets", [])
        if not isinstance(bullets, list):
            errors.append(_format_error(f"experience:{i}", "A3", "bullets is not a list."))
            continue
        for bullet in bullets:
            section = f"experience:{i}"
            if not isinstance(bullet, str):
                errors.append(_format_error(section, "A3", f"A bullet is not a plain string: {bullet!r}"))
                continue
            if "\t" in bullet:
                errors.append(_format_error(section, "A3", "Bullet contains a tab character."))
            if _BOX_DRAWING_RE.search(bullet):
                errors.append(_format_error(section, "A3", "Bullet contains a box-drawing character."))
            if "  " in bullet:
                errors.append(_format_error(section, "A3", "Bullet contains multiple consecutive spaces."))
            if "|" in bullet:
                errors.append(_format_error(section, "A3", "Bullet contains a markdown table pipe."))
            if "\n" in bullet:
                errors.append(_format_error(section, "A3", "Bullet contains an embedded newline."))
    return errors


# ---- Layer A4 -- Fact pass-through check ----------------------------------

_IMMUTABLE_FIELD_MAP = (
    ("company", "company"),
    ("title", "role_title"),
    ("start_date", "start_date"),
    ("end_date", "end_date"),
    ("location", "location"),
)


def _a4_fact_passthrough_check(resume: dict, profile: dict) -> list[str]:
    """Re-assert spec 03's invariant at the gate: company/role_title/dates/
    location byte-identical to master per entry; contact/education/
    certifications byte-identical to master. Spec 03 makes this
    structurally hard to violate; this exists so a future tailor-node
    refactor cannot quietly remove that property."""
    errors = []
    for i, entry in enumerate(resume.get("experience", [])):
        master_entry = profile["work_history"][i]
        for tailored_key, master_key in _IMMUTABLE_FIELD_MAP:
            if entry.get(tailored_key) != master_entry.get(master_key):
                errors.append(
                    _format_error(
                        f"experience:{i}",
                        "A4",
                        f'{tailored_key} "{entry.get(tailored_key)}" does not match master '
                        f'profile value "{master_entry.get(master_key)}".',
                    )
                )
    if resume.get("contact") != profile.get("metadata"):
        errors.append(_format_error("resume", "A4", "contact does not match master profile metadata."))
    if resume.get("education") != profile["education_and_certifications"].get("degrees"):
        errors.append(_format_error("resume", "A4", "education does not match master profile."))
    if resume.get("certifications") != profile["education_and_certifications"].get("certifications"):
        errors.append(_format_error("resume", "A4", "certifications does not match master profile."))
    return errors


# ---- Layer A5 -- Prohibited-Claim Deny-List -------------------------------


def _word_boundary_pattern(term: str) -> re.Pattern:
    """A plain \\b on both sides fails for a term that starts/ends in a
    non-word character (e.g. "C++" -- \\b needs a word/non-word transition,
    and there is none between two non-word characters) -- caught live via
    A5 silently missing "C++". Anchor each side only where the term's own
    edge character is actually alphanumeric."""
    left = r"\b" if term[0].isalnum() else ""
    right = r"\b" if term[-1].isalnum() else ""
    return re.compile(f"{left}{re.escape(term)}{right}", re.IGNORECASE)


def _a5_prohibited_claims_check(resume: dict, letter: str, profile: dict) -> list[str]:
    """The counterpart to A1: scan the generated resume AND the cover
    letter for any prohibited_claims term as a case-insensitive
    word-boundary match. The error quotes the candidate's own rule text
    verbatim, since it names the honest adjacent framing."""
    errors = []
    prohibited = prohibited_terms(profile)
    resume_sections = {"summary": resume.get("summary", "")}
    for i, entry in enumerate(resume.get("experience", [])):
        bullets = [b for b in entry.get("bullets", []) if isinstance(b, str)]
        resume_sections[f"experience:{i}"] = " ".join(bullets)
    resume_sections["skills"] = " ".join(s for s in resume.get("skills", []) if isinstance(s, str))

    for term, rule in prohibited.items():
        pattern = _word_boundary_pattern(term)
        for section, text in resume_sections.items():
            if pattern.search(text):
                errors.append(_format_error(section, "A5", f'Prohibited term "{term}" used. Rule: {rule}'))
        if pattern.search(letter):
            errors.append(_format_error("cover_letter", "A5", f'Prohibited term "{term}" used. Rule: {rule}'))
    return errors


# ---- Layer B1 -- Keyword density, 80% minimum -----------------------------


def keyword_density(resume: dict, keyword_profile: dict) -> float:
    """The B1 density ratio as plain arithmetic, reusable outside the
    validator (e.g. main.py's end-of-run report) so there is exactly one
    definition -- not re-derived a second time wherever the figure is
    needed. Denominator is keyword_profile["hard_keywords"] specifically
    (spec 02's field); numerator is those terms present as case-insensitive
    substrings anywhere in the generated resume's text. Returns 1.0 (no
    denominator, nothing to fail) when there are no hard keywords."""
    hard_keywords = keyword_profile.get("hard_keywords", [])
    if not hard_keywords:
        return 1.0
    resume_text = _resume_text_blob(resume).lower()
    missing = [tw for tw in hard_keywords if tw["term"].strip().lower() not in resume_text]
    return 1 - (len(missing) / len(hard_keywords))


def _b1_keyword_density(resume: dict, keyword_profile: dict) -> list[str]:
    """Computed in Python, not by the model -- it is arithmetic. Soft
    keywords are informational and do not gate."""
    hard_keywords = keyword_profile.get("hard_keywords", [])
    if not hard_keywords:
        return []
    density = keyword_density(resume, keyword_profile)
    if density >= 0.80:
        return []
    resume_text = _resume_text_blob(resume).lower()
    missing = [tw for tw in hard_keywords if tw["term"].strip().lower() not in resume_text]
    missing_sorted = sorted(missing, key=lambda tw: -tw["weight"])
    names = ", ".join(tw["term"] for tw in missing_sorted)
    return [
        _format_error(
            "resume",
            "B1",
            f"Keyword density {density:.2f} < 0.80. Missing high-weight terms: {names}",
        )
    ]


# ---- Layer B2/B3 -- Anti-apology + confidence-register scan ---------------


class ToneScanResponse(BaseModel):
    defensive_sentences: list[str]
    enthusiasm_sentences: list[str]


TONE_SCAN_SYSTEM_PROMPT = """\
You are Agent 4's tone auditor. You are given a cover letter. Return every
sentence, verbatim (copy it exactly, do not paraphrase), that falls into
either category below. If a category has no matching sentence, return an
empty list for it.

defensive_sentences -- reads as defensive, apologetic, hedged, or
gap-acknowledging: it acknowledges a missing requirement or absent
experience, hedges a qualifier on the candidate's own claims ("I believe I
could", "somewhat familiar with"), or pre-emptively explains a career gap,
pivot, or title mismatch.

enthusiasm_sentences -- substitutes enthusiasm for evidence ("I would be
thrilled", "passionate about") in place of a concrete claim -- i.e. a
sentence that COULD have named a specific accomplishment or number but
instead only expresses feeling. Ordinary, conventional business-letter
closings are NOT a violation of this rule even though they express a
positive sentiment: "I look forward to discussing...", "I welcome the
opportunity to...", "Thank you for your consideration" are standard
professional convention, not a substitute for evidence, and must NOT be
returned. Only flag a sentence that goes further than convention -- using
superlative or emotional language in place of a claim the letter otherwise
could have made concretely.

Return sentences, not a verdict -- this is what makes a finding actionable
and a false positive visible instead of mysterious.
"""

# Literal phrase-list check (spec 04 S3, B2) -- the exact prohibitions
# spec 03's cover-letter prompt names, checked in Python alongside the LLM
# call; the two are complementary and both feed the same error list.
PROHIBITION_PHRASE_PATTERNS = (
    r"while i don'?t have",
    r"although my background",
    r"i believe i could",
    r"i feel i would be",
    r"somewhat familiar with",
    r"i would be thrilled",
    r"passionate about",
)


def _b2_b3_tone_scan(letter: str) -> list[str]:
    errors = []
    letter_lower = letter.lower()
    for pattern in PROHIBITION_PHRASE_PATTERNS:
        m = re.search(pattern, letter_lower)
        if m:
            errors.append(
                _format_error("cover_letter", "B2", f'Defensive/hedging phrase matched: "{m.group()}"')
            )

    llm = get_llm().with_structured_output(ToneScanResponse, method="json_schema")
    result = llm.invoke([("system", TONE_SCAN_SYSTEM_PROMPT), ("human", f"Cover letter:\n\n{letter}")])
    for sentence in result.defensive_sentences:
        errors.append(_format_error("cover_letter", "B2", f'Defensive/apologetic/hedging sentence: "{sentence}"'))
    for sentence in result.enthusiasm_sentences:
        errors.append(_format_error("cover_letter", "B3", f'Enthusiasm-as-substitute sentence: "{sentence}"'))
    return errors


# ---- validation_node -------------------------------------------------------


def validation_node(state: GenerationState) -> dict:
    """Agent 4 -- three-layer validation gatekeeper (spec 04). Writes no
    candidate-facing text and never mutates tailored_resume_json or
    tailored_cover_letter. loop_count is incremented here and NOWHERE ELSE
    in the codebase (spec 02's single-writer rule); validation_errors is
    REPLACED per pass, not accumulated. All layers run every pass -- no
    short-circuit, so the writer nodes see every outstanding problem in one
    payload.
    """
    profile = state.master_experiences
    resume = state.tailored_resume_json
    letter = state.tailored_cover_letter

    errors: list[str] = []
    errors += _a1_tool_guardrail(resume, profile)
    errors += _a2_metric_guardrail(resume, profile)
    errors += _a3_layout_check(resume)
    errors += _a4_fact_passthrough_check(resume, profile)
    errors += _a5_prohibited_claims_check(resume, letter, profile)
    errors += _b1_keyword_density(resume, state.keyword_profile)
    errors += _b2_b3_tone_scan(letter)

    return {"validation_errors": errors, "loop_count": state.loop_count + 1}
