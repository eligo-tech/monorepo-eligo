"""Read the CVs an ATS import stored — a manual, rate-limited batch (ELI-104).

Not a request handler a recruiter reaches, and not scheduled: an operator
starts it (`.github/workflows/cv-parse.yml`, workflow_dispatch only) after the
one aiFind migration, and it reads each imported CV exactly once
(`candidate_documents.extracted_at`).

Same contract as every other CV reading here — the model PROPOSES, checks
decide, and only `verify_and_commit` writes:

  precondition   the file has text (PDF via pypdf, DOCX via its XML; a
                 binary .doc has no reader and is counted, not guessed)
  extract        the configured provider (`get_cv_extractor`), one call
  ground         the same grounding the CV upload runs: roles/education not
                 in the text are dropped, address/role not in the text are
                 capped below the review threshold, language levels not in
                 the text are dropped
  decide         per field, against the CANDIDATE AS IT IS NOW:
                   * the field is EMPTY and the value is GROUNDED (its text is
                     in the document; each skill/language item on its own)
                     → `verify_and_commit` fills it — committed when confident,
                     a review item when not; a receipt either way
                   * the field holds the SAME value → nothing
                   * the field holds ANOTHER value, or the value is not in the
                     document → a review item (an `enrichment_records` row with
                     `needs_human_review`), never a write
  persist        `extracted_at` set, scores recomputed

No LLM configured → nothing is read and nothing is marked: the files stay
stored and the batch can run again once a provider is set. The heuristic
fallback is deliberately NOT used for this: it would write regex guesses into
four hundred records nobody is looking at.

The AI reads at most `READ_LIMIT_CHARS` of a document (`extraction/base.py`);
a longer CV is read from the start only, and that is counted.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import io
import re
import uuid
import zipfile
from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.document_extraction import HUMAN_REVIEW_THRESHOLD, ExtractedField
from app.core.logging import get_logger
from app.domain.candidates import service as candidates_service
from app.domain.candidates.archive import live
from app.domain.candidates.languages import split_languages
from app.domain.candidates.models import Candidate
from app.domain.common.enums import ConfidenceSource, DocumentKind
from app.domain.documents import gate, parser
from app.domain.documents.extraction import get_cv_extractor
from app.domain.documents.extraction.base import READ_LIMIT_CHARS
from app.domain.documents.extraction.heuristic import HeuristicExtractor
from app.domain.documents.models import CandidateDocument
from app.domain.verification import service as verification
from app.domain.verification.schemas import ProposedChange

logger = get_logger(__name__)

AGENT = "cv_import_batch"
#: Seconds between two CVs: one provider call each, and a batch of hundreds
#: must not trip the provider's rate limit or starve the app's own calls.
PAUSE_SECONDS = 1.0
DEFAULT_LIMIT = 25

#: Extracted field → (candidate attribute, column length or None). Only the
#: FACTS a CV states verbatim; interpretations (motivation, relocation,
#: employment form, sex) are left to the recruiter.
_SCALARS: dict[str, tuple[str, int | None]] = {
    "email": ("email", 320),
    "phone": ("phone", 50),
    "first_name": ("first_name", 120),
    "last_name": ("last_name", 120),
    "date_of_birth": ("date_of_birth", 40),
    "street": ("street", 200),
    "postal_code": ("postal_code", 20),
    "city": ("city", 120),
    "country": ("country", 120),
    "location": ("location", 200),
    "current_title": ("current_title", 200),
    "current_company": ("current_company", 200),
    "linkedin_url": ("linkedin_url", 300),
    "xing_url": ("xing_url", 300),
    "notice_period": ("notice_period", 80),
    "availability": ("availability", 80),
    "total_years_experience": ("total_years_experience", 40),
}
_INTEGERS = {"current_salary": "current_salary", "expected_salary": "salary_expectation"}
_LISTS = {"skills": "skills", "languages": "languages"}


@dataclasses.dataclass
class BatchSummary:
    read: int = 0
    fields_written: int = 0
    fields_to_review: int = 0
    work_history_written: int = 0
    truncated: int = 0
    left: int = 0
    skipped: Counter = dataclasses.field(default_factory=Counter)
    stopped: str | None = None

    def merge(self, other: "BatchSummary") -> None:
        for f in ("read", "fields_written", "fields_to_review", "work_history_written", "truncated", "left"):
            setattr(self, f, getattr(self, f) + getattr(other, f))
        self.skipped.update(other.skipped)
        self.stopped = self.stopped or other.stopped

    def as_dict(self) -> dict[str, int | str]:
        out: dict[str, int | str] = {
            k: v for k, v in dataclasses.asdict(self).items() if k not in ("skipped", "stopped")
        }
        for reason, n in sorted(self.skipped.items()):
            out[f"skipped_{reason}"] = n
        if self.stopped:
            out["stopped"] = self.stopped
        return out


_DOCX_TEXT = re.compile(rb"<w:t(?:\s[^>]*)?>([^<]*)</w:t>")
_DOCX_BREAK = re.compile(rb"</w:p>|<w:br/>|<w:tab/>")


def docx_to_text(content: bytes) -> str:
    """The text of a .docx: its `word/document.xml`, runs joined, paragraphs
    on their own line. Enough to ground a CV; no layout is needed."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            xml = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError):
        return ""
    xml = _DOCX_BREAK.sub(b"<w:t>\n</w:t>", xml)
    import html

    return html.unescape(b"".join(_DOCX_TEXT.findall(xml)).decode("utf-8", errors="replace"))


def document_text(doc: CandidateDocument) -> str | None:
    """None when no reader exists for the type (a binary .doc)."""
    if doc.content_type == "application/pdf":
        return parser.pdf_to_text(doc.content)
    if doc.content_type.endswith("wordprocessingml.document"):
        return docx_to_text(doc.content)
    if doc.content_type == "text/plain":
        return doc.content.decode("utf-8", errors="replace")
    return None


def _empty(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _digits(value: str) -> int | None:
    match = re.search(r"\d[\d.\s’']*", value or "")
    digits = re.sub(r"\D", "", match.group(0)) if match else ""
    return int(digits) if digits else None


def _skill_in_text(skill: str, text: str) -> bool:
    from app.domain.documents.service import _skill_in_text as check

    return check(skill, text)


def decide(
    candidate: Candidate, fields: list[ExtractedField], text: str
) -> tuple[list[tuple[str, object, float]], list[tuple[str, str, float]]]:
    """Pure: `(writes, reviews)` for one candidate and one CV's fields.

    `writes` = (attribute, value, confidence) for EMPTY fields whose value is
    grounded in the text; `reviews` = (field, value, confidence) for anything
    the CV says that may not be written: not grounded, or the record already
    says something else. A value the record already holds is neither.
    """
    writes: list[tuple[str, object, float]] = []
    reviews: list[tuple[str, str, float]] = []
    for f in fields:
        value = (f.value or "").strip()
        if not value:
            continue
        if f.field in _SCALARS:
            attr, length = _SCALARS[f.field]
            current = getattr(candidate, attr)
            proposed: object = value[:length] if length else value
            grounded = gate.is_grounded(value, text) and (
                f.field != "email" or gate.email_is_valid(value)
            )
        elif f.field in _INTEGERS:
            attr = _INTEGERS[f.field]
            current = getattr(candidate, attr)
            proposed = _digits(value)
            grounded = proposed is not None and gate.is_grounded(value, text)
        elif f.field in _LISTS:
            attr = _LISTS[f.field]
            current = getattr(candidate, attr)
            items = (
                split_languages(value) if attr == "languages"
                else [s.strip() for s in re.split(r"[;,]", value) if s.strip()]
            ) or []
            check = _skill_in_text if attr == "skills" else (
                lambda item, t: gate.is_grounded(re.sub(r"\s*\(.*\)$", "", item), t)
            )
            kept = [i for i in items if check(i, text)]
            proposed = kept
            grounded = bool(kept)
        else:
            continue
        if not _empty(current):
            if str(current).strip().casefold() != str(proposed).strip().casefold():
                reviews.append((attr, value, f.confidence))
            continue
        if grounded:
            writes.append((attr, proposed, f.confidence))
        else:
            reviews.append((attr, value, min(f.confidence, HUMAN_REVIEW_THRESHOLD - 0.01)))
    return writes, reviews


async def _record(
    session: AsyncSession, candidate: Candidate, doc: CandidateDocument,
    field: str, value: object, confidence: float, *, write: bool,
) -> bool:
    """One field through the gate. True when it was written."""
    shown = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    change = ProposedChange(
        tenant_id=candidate.tenant_id,
        entity_type="candidate",
        entity_id=candidate.id,
        field=field,
        proposed_value=shown,
        source=ConfidenceSource.DOCUMENT_EXTRACTION,
        source_detail=f"{doc.filename} (Import)",
        confidence=max(0.0, min(1.0, confidence)),
    )

    def target_empty(_change: ProposedChange) -> tuple[bool, str]:
        if not write:
            return False, "not in the document, or the record already says otherwise — review"
        return _empty(getattr(candidate, field)), "field already filled — review"

    async def apply(_session: AsyncSession, _change: ProposedChange) -> None:
        setattr(candidate, field, value)

    result = await verification.verify_and_commit(
        session, change=change, agent=AGENT, postconditions=[target_empty], apply_hook=apply,
    )
    return result.committed


async def read_one(session: AsyncSession, doc: CandidateDocument, summary: BatchSummary) -> None:
    """Read one stored CV into its candidate. Commits."""
    from app.domain.documents.service import (
        _ground_address_and_role,
        _ground_languages,
        _ground_sections,
        _run_extractor,
    )

    candidate = await session.scalar(
        select(Candidate).where(
            Candidate.id == doc.candidate_id, Candidate.tenant_id == doc.tenant_id, live()
        )
    )
    now = dt.datetime.now(dt.UTC)
    if candidate is None:
        summary.skipped["candidate_gone"] += 1
        doc.extracted_at = now
        await session.commit()
        return
    text = await asyncio.to_thread(document_text, doc)
    if text is None:
        summary.skipped["no_reader"] += 1
        doc.extracted_at = now
        await session.commit()
        return
    pre = gate.evaluate(gate.PRECONDITIONS, {"document": {"text_chars": len(text)}})
    if any(not o.ok for o in pre):
        summary.skipped["no_text"] += 1  # a scan; OCR is not built
        doc.extracted_at = now
        await session.commit()
        return

    summary.truncated += int(len(text) > READ_LIMIT_CHARS)
    extracted, raw_sections, _name = await asyncio.to_thread(_run_extractor, text)
    sections, _, _ = _ground_sections(text, raw_sections)
    extracted, _ = _ground_address_and_role(text, extracted, sections)
    extracted, _ = _ground_languages(text, extracted)

    writes, reviews = decide(candidate, extracted, text)
    for attr, value, confidence in writes:
        written = await _record(session, candidate, doc, attr, value, confidence, write=True)
        summary.fields_written += int(written)
        summary.fields_to_review += int(not written)
    for attr, value, confidence in reviews:
        await _record(session, candidate, doc, attr, value, confidence, write=False)
        summary.fields_to_review += 1
    # Roles are grounded entry by entry above; they fill an EMPTY history only.
    if sections.work_history and not candidate.work_history:
        roles = [r.as_dict() for r in sections.work_history]
        if await _record(session, candidate, doc, "work_history", roles, 0.8, write=True):
            summary.work_history_written += 1
    if sections.education and _empty(candidate.education):
        await _record(
            session, candidate, doc, "education", [e.as_dict() for e in sections.education], 0.8, write=True
        )

    doc.extracted_at = now
    await session.flush()
    await candidates_service.recompute_scores(session, tenant_id=candidate.tenant_id, candidate=candidate)
    await session.commit()
    summary.read += 1


async def run(
    session: AsyncSession, *, tenant_id: uuid.UUID, limit: int = DEFAULT_LIMIT,
    pause: float = PAUSE_SECONDS,
) -> BatchSummary:
    """Up to `limit` imported CVs of one workspace that were never read."""
    summary = BatchSummary()
    pending = (
        await session.scalars(
            select(CandidateDocument.id)
            .where(
                CandidateDocument.tenant_id == tenant_id,
                CandidateDocument.kind == DocumentKind.CV.value,
                CandidateDocument.external_source.is_not(None),
                CandidateDocument.extracted_at.is_(None),
            )
            .order_by(CandidateDocument.created_at)
        )
    ).all()
    if not pending:
        return summary
    if isinstance(get_cv_extractor(), HeuristicExtractor):
        summary.skipped["no_llm"] += len(pending)
        summary.stopped = "no_llm"
        return summary
    for i, doc_id in enumerate(pending[:limit]):
        if i and pause:
            await asyncio.sleep(pause)
        doc = await session.get(CandidateDocument, doc_id)
        if doc is None:
            continue
        try:
            await read_one(session, doc, summary)
        except Exception as exc:  # one bad file must not end the batch
            await session.rollback()
            logger.warning("cv batch: %s failed (%s)", doc_id, type(exc).__name__)
            summary.skipped[f"error_{type(exc).__name__}"] += 1
            # Marked, so a file that always fails is not retried by every
            # following batch; the count says it happened.
            failed = await session.get(CandidateDocument, doc_id)
            if failed is not None:
                failed.extracted_at = dt.datetime.now(dt.UTC)
                await session.commit()
    summary.left = max(0, len(pending) - limit)
    return summary


async def run_all_workspaces(*, limit: int = DEFAULT_LIMIT) -> dict:
    """`run` for every workspace, each in a session pinned to it (RLS), the
    `limit` shared across them. The same loop as the retention job."""
    from app.core.database import SessionLocal, current_tenant_var
    from app.domain.tenants.models import Tenant

    async with SessionLocal() as session:
        tenants = (await session.scalars(select(Tenant.id))).all()
    total = BatchSummary()
    remaining = limit
    for tenant_id in tenants:
        token = current_tenant_var.set(str(tenant_id))
        try:
            async with SessionLocal() as session:
                part = await run(session, tenant_id=tenant_id, limit=max(remaining, 0))
        finally:
            current_tenant_var.reset(token)
        remaining -= part.read + sum(v for k, v in part.skipped.items() if k != "no_llm")
        total.merge(part)
    return total.as_dict()
