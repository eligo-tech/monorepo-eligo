"""ELI-104 part C: the manual batch that reads imported CVs.

Pinned: the model proposes, `verify_and_commit` writes — and only into an
EMPTY field, only a value the CV text actually contains. Anything else is a
review item, never a write. No LLM → nothing read, nothing marked.
"""

from __future__ import annotations

import io
import uuid
import zipfile

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.agents.document_extraction import ExtractedField
from app.core.database import SessionLocal
from app.domain.candidates.models import Candidate
from app.domain.documents import cv_batch
from app.domain.documents import service as documents_service
from app.domain.documents.extraction.base import CVSections, EducationEntry, ExtractionResult, WorkRole
from app.domain.documents.models import CandidateDocument
from app.domain.verification.models import EnrichmentRecord, Receipt

TENANT = uuid.UUID("00000000-0000-0000-0000-000000000001")

CV_TEXT = """Erika Beispiel
Musterstraße 1, 80331 München
Telefon +49 170 0000002
Senior SAP Consultant bei Muster Consulting GmbH (03/2019 - heute)
Kenntnisse: SAP FI, ABAP, Projektleitung
Sprachen: Deutsch, Englisch (C1)
"""


class FakeLLM:
    name = "fake-llm"

    def __init__(self, fields: list[ExtractedField], sections: CVSections | None = None) -> None:
        self.fields, self.sections, self.calls = fields, sections or CVSections(), 0

    def extract(self, text: str) -> list[ExtractedField]:
        return self.fields

    def extract_all(self, text: str) -> ExtractionResult:
        self.calls += 1
        return ExtractionResult(fields=self.fields, sections=self.sections)


def _use(monkeypatch, extractor) -> None:
    monkeypatch.setattr(cv_batch, "get_cv_extractor", lambda: extractor)
    monkeypatch.setattr(documents_service, "get_cv_extractor", lambda: extractor)


async def _candidate_with_cv(text: str = CV_TEXT, **fields) -> uuid.UUID:
    async with SessionLocal() as s:
        row = Candidate(tenant_id=TENANT, full_name="Erika Beispiel",
                        external_source="aifind", external_id="k1", **fields)
        s.add(row)
        await s.flush()
        s.add(CandidateDocument(
            tenant_id=TENANT, candidate_id=row.id, kind="cv", filename="CV_Erika.txt",
            content_type="text/plain", byte_size=len(text.encode()), content=text.encode(),
            external_source="aifind", external_id="att-1",
        ))
        await s.commit()
        return row.id


def _f(field: str, value: str, confidence: float = 0.9) -> ExtractedField:
    return ExtractedField(field=field, value=value, confidence=confidence)


async def _run(limit: int = 25) -> cv_batch.BatchSummary:
    async with SessionLocal() as s:
        return await cv_batch.run(s, tenant_id=TENANT, limit=limit, pause=0)


async def test_grounded_values_fill_empty_fields_with_receipts(monkeypatch) -> None:
    _use(monkeypatch, FakeLLM(
        [_f("phone", "+49 170 0000002"), _f("city", "München"), _f("skills", "SAP FI, ABAP, Kubernetes")],
        CVSections(work_history=[WorkRole(title="Senior SAP Consultant", company="Muster Consulting GmbH",
                                          start_date="03/2019", end_date="heute")]),
    ))
    candidate_id = await _candidate_with_cv()
    summary = await _run()
    # phone, city, skills — and title + employer read off the open role
    assert summary.read == 1 and summary.fields_written == 5 and summary.work_history_written == 1
    async with SessionLocal() as s:
        row = await s.get(Candidate, candidate_id)
        doc = await s.scalar(select(CandidateDocument))
        writes = (await s.scalars(select(Receipt).where(Receipt.action == "write"))).all()
    assert row.phone == "+49 170 0000002"
    assert row.city == "München"
    # Each skill must stand in the text on its own; Kubernetes does not.
    assert row.skills == ["SAP FI", "ABAP"]
    assert row.work_history[0]["company"] == "Muster Consulting GmbH"
    assert doc.extracted_at is not None
    assert row.current_company == "Muster Consulting GmbH"
    assert len(writes) == 6
    assert row.verification_score > 0  # now backed by evidence


async def test_a_recruiters_value_is_kept_and_the_cv_reading_goes_to_review(monkeypatch) -> None:
    _use(monkeypatch, FakeLLM([_f("phone", "+49 170 0000002"), _f("city", "München")]))
    candidate_id = await _candidate_with_cv(phone="+49 30 1111111", city="München")
    summary = await _run()
    async with SessionLocal() as s:
        row = await s.get(Candidate, candidate_id)
        review = (await s.scalars(select(EnrichmentRecord).where(EnrichmentRecord.needs_human_review))).all()
    assert row.phone == "+49 30 1111111"
    assert [r.field for r in review] == ["phone"]  # same city: nothing to say
    assert summary.fields_written == 0 and summary.fields_to_review == 1


async def test_a_value_not_in_the_cv_is_never_written(monkeypatch) -> None:
    _use(monkeypatch, FakeLLM([_f("current_company", "Erfundene AG"), _f("email", "erika@example.test")]))
    candidate_id = await _candidate_with_cv()
    summary = await _run()
    async with SessionLocal() as s:
        row = await s.get(Candidate, candidate_id)
    assert row.current_company is None and row.email is None
    assert summary.fields_to_review == 2


async def test_each_cv_is_read_once(monkeypatch) -> None:
    llm = FakeLLM([_f("city", "München")])
    _use(monkeypatch, llm)
    await _candidate_with_cv()
    await _run()
    second = await _run()
    assert llm.calls == 1 and second.read == 0


async def test_without_an_llm_nothing_is_read_or_marked(monkeypatch) -> None:
    from app.domain.documents.extraction.heuristic import HeuristicExtractor

    _use(monkeypatch, HeuristicExtractor())
    await _candidate_with_cv()
    summary = await _run()
    assert summary.stopped == "no_llm" and summary.read == 0
    async with SessionLocal() as s:
        doc = await s.scalar(select(CandidateDocument))
    assert doc.extracted_at is None  # the next run, with a provider, reads it


async def test_a_file_uploaded_by_hand_is_not_touched(monkeypatch) -> None:
    llm = FakeLLM([_f("city", "München")])
    _use(monkeypatch, llm)
    async with SessionLocal() as s:
        row = Candidate(tenant_id=TENANT, full_name="Hand Upload")
        s.add(row)
        await s.flush()
        s.add(CandidateDocument(tenant_id=TENANT, candidate_id=row.id, kind="cv", filename="cv.txt",
                                content_type="text/plain", byte_size=3, content=b"abc"))
        await s.commit()
    assert (await _run()).read == 0 and llm.calls == 0


async def test_the_limit_leaves_the_rest_for_the_next_batch(monkeypatch) -> None:
    _use(monkeypatch, FakeLLM([_f("city", "München")]))
    await _candidate_with_cv()
    async with SessionLocal() as s:
        row = Candidate(tenant_id=TENANT, full_name="Zweite Person", external_source="aifind", external_id="k2")
        s.add(row)
        await s.flush()
        s.add(CandidateDocument(tenant_id=TENANT, candidate_id=row.id, kind="cv", filename="CV2.txt",
                                content_type="text/plain", byte_size=len(CV_TEXT), content=CV_TEXT.encode(),
                                external_source="aifind", external_id="att-2"))
        await s.commit()
    first = await _run(limit=1)
    assert first.read == 1 and first.left == 1


def test_a_docx_is_read_from_its_xml() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", (
            '<w:document><w:body><w:p><w:r><w:t>Erika Beispiel</w:t></w:r></w:p>'
            '<w:p><w:r><w:t xml:space="preserve">SAP &amp; ABAP</w:t></w:r></w:p></w:body></w:document>'
        ))
    text = cv_batch.docx_to_text(buf.getvalue())
    assert "Erika Beispiel" in text and "SAP & ABAP" in text
    assert cv_batch.docx_to_text(b"not a zip") == ""


def test_education_entry_shape_is_the_records() -> None:
    assert set(EducationEntry().as_dict()) == {"degree", "institution", "location", "start_date", "end_date"}


async def test_the_operator_route_runs_every_workspace(monkeypatch) -> None:
    from app.core.config import settings
    from app.main import app as fastapi_app

    _use(monkeypatch, FakeLLM([_f("city", "München")]))
    from app.domain.tenants.models import Tenant

    async with SessionLocal() as s:
        if await s.get(Tenant, TENANT) is None:
            s.add(Tenant(id=TENANT, name="Test", clerk_org_id="org_test"))
            await s.commit()
    await _candidate_with_cv()
    monkeypatch.setattr(settings, "ingest_token", "t" * 44)
    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://t") as client:
        r = await client.post(
            "/api/v1/candidates/maintenance/parse-imported-cvs",
            headers={"Authorization": "Bearer " + "t" * 44},
        )
    assert r.status_code == 200, r.text
    assert r.json()["read"] == 1
