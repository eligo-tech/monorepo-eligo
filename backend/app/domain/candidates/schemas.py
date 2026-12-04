"""Pydantic v2 contracts for the candidates domain.

Response shape mirrors the frontend mock data: name, email, phone,
current_title/current_company, skills[], verification_score.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.candidates.languages import normalise_languages
from app.domain.common.enums import EmploymentForm, WorkPermitStatus

# Pragmatic e-mail shape check — mirrors the extraction gate's validator. Not a
# full RFC 5322 parser; rejects the obvious garbage (missing @, no domain dot).
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CandidateBase(BaseModel):
    full_name: str
    email: str | None = None
    phone: str | None = None
    current_title: str | None = None
    current_company: str | None = None
    location: str | None = None
    skills: list[str] = Field(default_factory=list)
    work_history: list[dict] = Field(default_factory=list)
    salary_expectation: int | None = None
    salary_currency: str = "EUR"
    availability_weeks: int | None = None
    work_permit: WorkPermitStatus = WorkPermitStatus.UNKNOWN

    # Extended profile (aiFind field set) — all optional.
    first_name: str | None = None
    last_name: str | None = None
    sex: str | None = None
    name_prefix: str | None = None
    date_of_birth: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str | None = None
    linkedin_url: str | None = None
    xing_url: str | None = None
    #: Every industry worked in, in the candidate's own career order.
    industries: list[str] | None = None
    employment_type: str | None = None
    #: "festanstellung" | "freelance" | "beides" — see EmploymentForm.
    employment_form: EmploymentForm | None = None
    willing_to_relocate: str | None = None
    notice_period: str | None = None
    availability: str | None = None
    total_years_experience: str | None = None
    current_salary: int | None = None
    salary_minimum: int | None = None
    profile_summary: str | None = None
    #: "Schwerpunkte" — what the person is known for, as items.
    focus_areas: list[str] | None = None
    #: "Technisches Know-how" in prose, qualifiers kept. Separate from
    #: `skills`, which is the token list the hard filters read.
    technical_profile: str | None = None
    interview_availability: str | None = None
    other_processes: str | None = None
    other_process_companies: list[str] | None = None
    #: "Weitere relevante Punkte" — the open tail of the Gesprächs-
    #: zusammenfassung. No length cap: it is a free-text note.
    other_notes: str | None = None
    languages: list[str] | None = None
    # Structured entries ({degree, institution, dates}) or legacy strings.
    education: list[dict] | list[str] | None = None
    working_experience: list[str] | None = None
    motivation: str | None = None
    source: str | None = None


class CandidateCreate(CandidateBase):
    tenant_id: uuid.UUID | None = None
    merged_identities: list[str] = Field(default_factory=list)
    #: The person was erased here on request and has since come back of their
    #: own accord. Without it, adding someone erased is refused (409).
    override_suppression: bool = False

    #: ELI-56: "Englisch (fließend)" is stored as "Englisch (Fließend)"; an
    #: entry without a level stays as it is.
    @field_validator("languages")
    @classmethod
    def _languages(cls, v: list[str] | None) -> list[str] | None:
        return normalise_languages(v)


class CandidateUpdate(BaseModel):
    """PATCH payload for a manual recruiter edit of a candidate.

    Every field is optional; only the fields actually sent are applied
    (``model_dump(exclude_unset=True)``). Each changed field is committed
    through the verification gate as a ``HUMAN_VERIFIED`` change (confidence
    1.0), so the edit leaves an append-only receipt + ``EnrichmentRecord`` —
    the value stays as auditable as an agent-proposed one.
    """

    #: Setting an address of someone erased here is refused (409) unless they
    #: came back of their own accord.
    override_suppression: bool = False

    #: The ``updated_at`` the editor was opened on, echoed back so the server
    #: can tell a fresh edit from one written against a record somebody else
    #: has since changed. **Control, not content** — `update_candidate` pops
    #: it before the field loop, and
    #: `test_candidates_concurrent_edit.py::test_the_baseline_is_not_a_writable_field`
    #: fails if it ever reaches a column.
    #:
    #: Optional on purpose. Omitting it means "write regardless", which is
    #: what the importers, the seed script and every existing API client do;
    #: adding the check as a requirement would have broken all of them to
    #: protect a two-person workspace. The cockpit always sends it.
    base_updated_at: dt.datetime | None = None

    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    current_title: str | None = None
    current_company: str | None = None
    location: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    sex: str | None = None
    name_prefix: str | None = None
    date_of_birth: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str | None = None
    linkedin_url: str | None = None
    xing_url: str | None = None
    industries: list[str] | None = None
    employment_type: str | None = None
    employment_form: EmploymentForm | None = None
    willing_to_relocate: str | None = None
    notice_period: str | None = None
    availability: str | None = None
    total_years_experience: str | None = None
    current_salary: int | None = Field(default=None, ge=0)
    salary_expectation: int | None = Field(default=None, ge=0)
    salary_minimum: int | None = Field(default=None, ge=0)
    profile_summary: str | None = None
    focus_areas: list[str] | None = None
    technical_profile: str | None = None
    interview_availability: str | None = None
    other_processes: str | None = None
    other_process_companies: list[str] | None = None
    other_notes: str | None = None
    salary_currency: str | None = None
    availability_weeks: int | None = Field(default=None, ge=0)
    work_permit: WorkPermitStatus | None = None
    source: str | None = None
    motivation: str | None = None
    skills: list[str] | None = None
    languages: list[str] | None = None
    # Structured entries ({degree, institution, dates}) or legacy strings.
    education: list[dict] | list[str] | None = None
    working_experience: list[str] | None = None
    # Structured CV roles ({title, company, location, dates, highlights}).
    work_history: list[dict] | None = None

    @field_validator("languages")
    @classmethod
    def _languages(cls, v: list[str] | None) -> list[str] | None:
        return normalise_languages(v)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: str | None) -> str | None:
        """Reject a malformed e-mail with 422; treat blank as "clear" (None)."""
        if v is None:
            return None
        v = v.strip()
        if v == "":
            return None
        if not _EMAIL_RE.match(v):
            raise ValueError("invalid e-mail address")
        return v


class CandidateRead(CandidateBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    merged_identities: list[str] = Field(default_factory=list)

    #: ELI-107: the first dedup run (ELI-104) stored merge objects here
    #: instead of "source:id" strings; migration 0091 rewrites them. Read
    #: one that is left as its import id rather than failing the record.
    @field_validator("merged_identities", mode="before")
    @classmethod
    def _identities_as_strings(cls, value):
        out: list[str] = []
        for item in value or []:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict) and item.get("source") and item.get("external_id"):
                out.append(f"{item['source']}:{item['external_id']}")
        return out
    #: Share of key fields with evidence behind them (committed record naming
    #: a checkable source). 0 for an imported record — nothing was checked.
    verification_score: float
    #: Share of key fields that merely have a value.
    completeness_score: float = 0.0
    #: ELI-32: marked "Nicht mehr kontaktieren", and why (a code).
    do_not_contact_at: dt.datetime | None = None
    do_not_contact_reason: str | None = None
    #: ELI-72: deleted ("Kandidat löschen"). Only the archive/restore
    #: responses ever carry a value — every read leaves an archived one out.
    archived_at: dt.datetime | None = None
    #: ELI-104: whether a file of kind `cv` is stored for this person. Only
    #: the LIST fills it (one EXISTS-style query, no bytes read); None
    #: everywhere else means "not asked", never "no CV".
    has_cv: bool | None = None
    created_at: dt.datetime
    updated_at: dt.datetime


class CompetingEmployerRead(BaseModel):
    """One company that is interviewing this tenant's candidates.

    A business-development signal, not a record of fact: the names come from
    what candidates said in their Qualifikationsgespräch.
    """

    company: str
    candidate_count: int
    #: Who named it — the recruiter needs to know whom to ask for detail.
    candidates: list[str]
