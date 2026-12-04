"""ELI-111: an imported candidate's skills, from their own CV.

An ATS import (aiFind) delivered its own keyword list per person — a median
of 57 entries, up to 455, many generic words ("Planung", "Brand"); the
Kandidaten page counted 9037 "technologies" for 420 people (ELI-110). The
CV batch (`cv_batch.py`, ELI-104) already read the CVs but fills only EMPTY
fields, so each CV's skill list waits as an `enrichment_records` review row
("field already filled — review").

This takes that row, keeps ONLY the skills the CV itself names — item by
item, `_skill_in_text`, the same word rule the batch uses; the row's text is
a model's proposal, not evidence — and replaces `skills` with them through
`verify_and_commit`. The import's list is kept in `source_skills`: raw
data, not shown, never matched on. NULL there = not yet replaced, so a
second run changes nothing.

Left alone: a candidate entered in Eligo (no `external_source`), one with
no CV review row, one whose CV file is gone or unreadable, one whose CV names
none of the proposed skills. Low confidence → review, as everywhere.
No LLM call: the CVs were read once already.
"""

from __future__ import annotations

import dataclasses
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.candidates.archive import live
from app.domain.candidates.models import Candidate
from app.domain.common.enums import ConfidenceSource
from app.domain.documents.cv_batch import _skill_in_text, document_text
from app.domain.documents.models import CandidateDocument
from app.domain.verification import service as verification
from app.domain.verification.models import EnrichmentRecord
from app.domain.verification.schemas import ProposedChange

AGENT = "cv_skills_replace"
_SUFFIX = " (Import)"


@dataclasses.dataclass
class Report:
    candidates: int = 0
    would_replace: int = 0
    replaced: int = 0
    to_review: int = 0
    skills_before: int = 0
    skills_after: int = 0
    skipped: Counter = dataclasses.field(default_factory=Counter)

    def as_dict(self) -> dict:
        return {**dataclasses.asdict(self), "skipped": dict(self.skipped)}


def grounded_skills(proposed: str, text: str) -> list[str]:
    """The proposal's items the text names as words of their own, first
    spelling kept, duplicates (case-insensitive) dropped, order kept."""
    out: list[str] = []
    seen: set[str] = set()
    for item in re.split(r"[;,]", proposed or ""):
        item = item.strip()
        key = item.casefold()
        if not item or key in seen:
            continue
        if _skill_in_text(item, text):
            seen.add(key)
            out.append(item)
    return out


async def _latest_review(session: AsyncSession, candidate: Candidate) -> EnrichmentRecord | None:
    return await session.scalar(
        select(EnrichmentRecord)
        .where(
            EnrichmentRecord.tenant_id == candidate.tenant_id,
            EnrichmentRecord.entity_type == "candidate",
            EnrichmentRecord.entity_id == candidate.id,
            EnrichmentRecord.field == "skills",
            EnrichmentRecord.committed.is_(False),
            EnrichmentRecord.needs_human_review.is_(True),
            EnrichmentRecord.source_detail.like(f"%{_SUFFIX}"),
        )
        .order_by(EnrichmentRecord.created_at.desc())
        .limit(1)
    )


async def _cv(session: AsyncSession, candidate: Candidate, filename: str) -> CandidateDocument | None:
    return await session.scalar(
        select(CandidateDocument)
        .where(
            CandidateDocument.tenant_id == candidate.tenant_id,
            CandidateDocument.candidate_id == candidate.id,
            CandidateDocument.filename == filename,
        )
        .order_by(CandidateDocument.created_at.desc())
        .limit(1)
    )


async def replace_import_skills(session: AsyncSession, *, tenant_id, apply: bool) -> Report:
    """List only unless `apply`. Commits once at the end when applying."""
    report = Report()
    candidates = (
        await session.scalars(
            select(Candidate).where(
                Candidate.tenant_id == tenant_id,
                Candidate.external_source.is_not(None),
                Candidate.source_skills.is_(None),
                live(),
            )
        )
    ).all()
    for candidate in candidates:
        report.candidates += 1
        row = await _latest_review(session, candidate)
        if row is None:
            report.skipped["no_cv_skills"] += 1
            continue
        doc = await _cv(session, candidate, (row.source_detail or "")[: -len(_SUFFIX)])
        text = document_text(doc) if doc is not None else None
        if not text:
            report.skipped["cv_unreadable"] += 1
            continue
        skills = grounded_skills(row.proposed_value or "", text)
        if not skills:
            report.skipped["nothing_grounded"] += 1
            continue
        report.would_replace += 1
        report.skills_before += len(candidate.skills or [])
        report.skills_after += len(skills)
        if not apply:
            continue

        before = list(candidate.skills or [])

        def every_skill_in_cv(_change: ProposedChange, skills=skills, text=text) -> tuple[bool, str]:
            ok = all(_skill_in_text(s, text) for s in skills)
            return ok, "every skill named in the CV" if ok else "a skill is not in the CV"

        async def write(_session: AsyncSession, _change: ProposedChange,
                        candidate=candidate, skills=skills, before=before) -> None:
            candidate.source_skills = before
            candidate.skills = skills

        result = await verification.verify_and_commit(
            session,
            change=ProposedChange(
                tenant_id=candidate.tenant_id,
                entity_type="candidate",
                entity_id=candidate.id,
                field="skills",
                proposed_value=", ".join(skills),
                source=ConfidenceSource.DOCUMENT_EXTRACTION,
                source_detail=f"{doc.filename}{_SUFFIX} · ersetzt die Stichwortliste des Imports",
                confidence=row.confidence,
            ),
            agent=AGENT,
            postconditions=[every_skill_in_cv],
            apply_hook=write,
        )
        if result.committed:
            report.replaced += 1
        else:
            report.to_review += 1
    if apply:
        await session.commit()
    return report
