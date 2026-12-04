"""ELI-111 (ELI-110 option 2): an imported candidate's skills come from their CV.

aiFind delivered its own keyword list per person — a median of 57 entries, up
to 455, many of them generic words ("Planung", "Brand"). The CV batch
(ELI-104) already read the CVs, but only fills EMPTY fields, so the CV's skill
list waits as a review row. This replaces the import's list with it.

What must hold:
  * only skills the CV itself names, item by item — the review row's text is
    a model's proposal, not evidence;
  * the import's list is kept as raw data (`source_skills`), never lost;
  * through `verify_and_commit`: a receipt names the field, never a value;
  * a candidate entered in Eligo, one without a CV review row, or one whose
    CV names none of the proposed skills is left alone;
  * a second run changes nothing;
  * every written row still reads through `CandidateRead` (ELI-107).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.candidates.models import Candidate
from app.domain.candidates.schemas import CandidateRead
from app.domain.common.enums import ConfidenceSource
from app.domain.documents import cv_skills
from app.domain.documents.models import CandidateDocument
from app.domain.verification.models import EnrichmentRecord, Receipt

T = settings.default_tenant_id

CV_TEXT = (
    "Lebenslauf Erika Beispiel\n"
    "Kenntnisse: Python, Docker, Kubernetes\n"
    "Spring  Boot Projekte bei der Muster GmbH\n"
)


async def _imported(name: str, skills: list[str], *, ext: str | None = "af-1") -> uuid.UUID:
    async with SessionLocal() as s:
        c = Candidate(tenant_id=T, full_name=name, skills=skills,
                      external_source="aifind" if ext else None, external_id=ext)
        s.add(c)
        await s.commit()
        return c.id


async def _cv(cid: uuid.UUID, text: str = CV_TEXT, filename: str = "Lebenslauf.txt") -> None:
    async with SessionLocal() as s:
        s.add(CandidateDocument(tenant_id=T, candidate_id=cid, kind="cv", filename=filename,
                                content_type="text/plain", byte_size=len(text), content=text.encode()))
        await s.commit()


async def _review(cid: uuid.UUID, value: str, *, filename: str = "Lebenslauf.txt",
                  confidence: float = 1.0) -> None:
    async with SessionLocal() as s:
        s.add(EnrichmentRecord(
            tenant_id=T, entity_type="candidate", entity_id=cid, field="skills",
            proposed_value=value, source=ConfidenceSource.DOCUMENT_EXTRACTION,
            source_detail=f"{filename} (Import)", confidence=confidence,
            committed=False, needs_human_review=True, reason="field already filled — review",
        ))
        await s.commit()


async def _run(apply: bool) -> cv_skills.Report:
    async with SessionLocal() as s:
        return await cv_skills.replace_import_skills(s, tenant_id=T, apply=apply)


async def test_the_cv_list_replaces_the_import_list_item_by_item_grounded() -> None:
    cid = await _imported("Erika Beispiel", ["Planung", "Brand", "Python"])
    await _cv(cid)
    # "Golang" is the model's — the CV never names it.
    await _review(cid, "Python; Docker; Golang; Spring Boot; docker")

    report = await _run(apply=True)
    assert report.replaced == 1

    async with SessionLocal() as s:
        c = await s.get(Candidate, cid)
        assert c.skills == ["Python", "Docker", "Spring Boot"]
        assert c.source_skills == ["Planung", "Brand", "Python"]
        assert CandidateRead.model_validate(c).skills == ["Python", "Docker", "Spring Boot"]
        receipts = (await s.scalars(select(Receipt).where(Receipt.subject_id == str(cid)))).all()
    assert receipts
    flat = str([r.payload for r in receipts]) + str([r.summary for r in receipts])
    assert "Docker" not in flat and "Planung" not in flat


async def test_list_only_writes_nothing_and_says_what_it_would_do() -> None:
    cid = await _imported("Erika Beispiel", ["Planung"])
    await _cv(cid)
    await _review(cid, "Python; Docker")

    report = await _run(apply=False)
    assert report.would_replace == 1 and report.replaced == 0
    async with SessionLocal() as s:
        c = await s.get(Candidate, cid)
        assert c.skills == ["Planung"] and c.source_skills is None


async def test_left_alone_eligo_candidates_no_review_row_nothing_grounded() -> None:
    own = await _imported("Eigen Angelegt", ["Java"], ext=None)
    await _cv(own)
    await _review(own, "Python")
    no_row = await _imported("Ohne Vorschlag", ["Planung"], ext="af-2")
    await _cv(no_row)
    nothing = await _imported("Nichts Belegt", ["Planung"], ext="af-3")
    await _cv(nothing)
    await _review(nothing, "Golang; Rust")

    report = await _run(apply=True)
    assert report.replaced == 0
    assert report.skipped["nothing_grounded"] == 1
    async with SessionLocal() as s:
        for cid, before in ((own, ["Java"]), (no_row, ["Planung"]), (nothing, ["Planung"])):
            assert (await s.get(Candidate, cid)).skills == before


async def test_a_second_run_changes_nothing() -> None:
    cid = await _imported("Erika Beispiel", ["Planung"])
    await _cv(cid)
    await _review(cid, "Python; Docker")
    assert (await _run(apply=True)).replaced == 1
    again = await _run(apply=True)
    assert again.replaced == 0 and again.would_replace == 0
    async with SessionLocal() as s:
        c = await s.get(Candidate, cid)
        assert c.source_skills == ["Planung"] and c.skills == ["Python", "Docker"]


async def test_low_confidence_goes_to_review_not_into_the_record() -> None:
    cid = await _imported("Erika Beispiel", ["Planung"])
    await _cv(cid)
    await _review(cid, "Python; Docker", confidence=0.65)
    report = await _run(apply=True)
    assert report.replaced == 0 and report.to_review == 1
    async with SessionLocal() as s:
        c = await s.get(Candidate, cid)
        assert c.skills == ["Planung"] and c.source_skills is None
