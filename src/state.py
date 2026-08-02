"""State management & master profile schema.

GenerationState is the single object every node in the graph reads and
writes. data/master_profile.json is the sole factual authority for the
Zero-Hallucination Guardrail (spec 04); this module reads it and never
writes it -- there is no write path anywhere below, by construction.
"""

import json
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

_DATE_RE = re.compile(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4}$")


class GenerationState(BaseModel):
    """Shared state threaded through every node in the graph via LangGraph's
    partial-state merge. All defaults are non-`None` empty values so
    consumers can treat "not yet produced" and "produced and empty" the same
    way without a two-branch guard.
    """

    model_config = ConfigDict(strict=True)

    target_job_description: str = ""
    master_experiences: dict = Field(default_factory=dict)
    extracted_keywords: list[str] = Field(default_factory=list)
    keyword_profile: dict = Field(default_factory=dict)
    """hard_keywords / soft_keywords / priority_ratio (Agent 1's output).
    extracted_keywords is DERIVED from this in Python -- hard_keywords +
    soft_keywords, flattened to terms, sorted by descending weight -- never
    generated separately by the model."""
    target_persona: str = ""
    tailored_resume_json: dict = Field(default_factory=dict)
    tailored_cover_letter: str = ""
    validation_errors: list[str] = Field(default_factory=list)
    """REPLACED on each validation pass, never appended across passes.
    Errors fixed in loop N must not persist into loop N+1's feedback."""
    loop_count: int = 0
    """Incremented by the validation node ONLY, exactly once per validation
    pass. No other node touches this field -- the single-writer rule is what
    makes the max-3 loop bound (spec 05) auditable."""


class Metadata(BaseModel):
    name: str
    email: str
    phone: str
    location: str
    linkedin: str
    github: str


class WorkHistoryEntry(BaseModel):
    company: str
    role_title: str
    location: str
    start_date: str
    end_date: str
    core_metrics: dict[str, str]
    bullet_points_raw: list[str]

    @field_validator("start_date")
    @classmethod
    def _validate_start_date(cls, v: str) -> str:
        if not _DATE_RE.match(v):
            raise ValueError(
                f"work_history.start_date must be 'MMM YYYY' (e.g. 'Dec 2021'), got {v!r}"
            )
        return v

    @field_validator("end_date")
    @classmethod
    def _validate_end_date(cls, v: str) -> str:
        if v != "Present" and not _DATE_RE.match(v):
            raise ValueError(
                f"work_history.end_date must be 'MMM YYYY' or the literal 'Present', got {v!r}"
            )
        return v


class ProjectEntry(BaseModel):
    title: str
    context: str
    core_metrics: dict[str, str]
    bullet_points: list[str]


class Degree(BaseModel):
    type: str
    major: str
    institution: str
    date: str
    advanced_coursework: list[str] | None = None
    honors: str | None = None
    gpa: str | None = None


class Certification(BaseModel):
    title: str
    issuer: str
    date: str


class EducationAndCertifications(BaseModel):
    degrees: list[Degree]
    certifications: list[Certification]


class ProhibitedClaim(BaseModel):
    term: str
    rule: str
    confirmed: bool = True


class MasterProfile(BaseModel):
    """The candidate's immutable factual master data. Read-only: the system
    reads this file and never modifies it. Adding a fact the candidate does
    not actually have is the one failure mode this whole architecture is
    built to prevent -- the profile is the only place a new fact can enter,
    and only the candidate puts it there.
    """

    metadata: Metadata
    professional_summary: str
    global_immutable_skills: dict[str, list[str]]
    work_history: list[WorkHistoryEntry]
    selected_projects: list[ProjectEntry]
    education_and_certifications: EducationAndCertifications
    prohibited_claims: list[ProhibitedClaim]

    @field_validator("professional_summary")
    @classmethod
    def _non_empty_summary(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("professional_summary must be a non-empty string")
        return v


def load_master_profile(path: str) -> dict:
    """Load and validate data/master_profile.json (or its example twin).

    Raises pydantic.ValidationError, naming the offending field, on: a
    missing required top-level key; a work_history entry missing
    company/role_title/start_date/end_date; a date not matching 'MMM YYYY'
    (or 'Present' in end_date only); an absent core_metrics or
    bullet_points_raw key (empty is legal -- absent means the author forgot
    the key); or a prohibited_claims entry missing term or rule.
    """
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    profile = MasterProfile.model_validate(raw)
    return profile.model_dump()


def authorized_terms(profile: dict) -> set[str]:
    """Every value in every global_immutable_skills category, lowercased and
    whitespace-normalized. Agent 1's allow-list (spec 04, check A1)."""
    terms: set[str] = set()
    for category_terms in profile["global_immutable_skills"].values():
        for term in category_terms:
            terms.add(re.sub(r"\s+", " ", term.strip().lower()))
    return terms


def prohibited_terms(profile: dict) -> dict[str, str]:
    """{lowercased term: rule}, with slash-separated entries
    (e.g. "Snowflake / BigQuery / Redshift") split into their individual
    terms so a substring scan can match any one of them. The deny-list
    (spec 04, check A5)."""
    terms: dict[str, str] = {}
    for entry in profile["prohibited_claims"]:
        rule = entry["rule"]
        for part in entry["term"].split("/"):
            terms[re.sub(r"\s+", " ", part.strip().lower())] = rule
    return terms
