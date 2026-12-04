"""ELI-104: every CV, note and detail field of a workspace's aiFind candidates.

What these pin, in order of how badly a mistake would hurt:

1. The import ENRICHES the candidates the workspace already has — matched on
   (external_source, external_id) — and never creates a second record, never
   overwrites a value a recruiter set, never touches a deleted person.
2. A file is stored once. A re-run after a partial failure skips what it
   holds without downloading it again, and a run stops at its byte budget.
3. What a file IS comes from its name, because the source's own CV flag is
   false on a file literally called "CV_….pdf".
4. A download sends the bearer token only to the workspace's own instance,
   and a 200 that is not the promised file (a login page) is not stored.

The payloads in `fixtures/aifind/` have the shape the running app sends and
receives; every name, number and id in them is invented.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core import secrets
from app.core.database import SessionLocal
from app.domain.atsimport import documents as files
from app.domain.atsimport import service as importer
from app.domain.atsimport.connectors import aifind
from app.domain.atsimport.connectors.base import (
    AtsExport,
    Credentials,
    DocumentSource,
    FetchedDocument,
    SourcedCandidate,
)
from app.domain.candidates.models import Candidate
from app.domain.documents.models import CandidateDocument
from app.domain.managers.models import ManagerInteraction

FIXTURES = Path(__file__).parent / "fixtures" / "aifind"
HOST = "muster.apps.aifind.de"
TENANT = uuid.UUID("00000000-0000-0000-0000-000000000001")
EXT = "6650aa01f1c2b3d4e5f60001"
PDF = b"%PDF-1.4\n% synthetic test file\n"


def _detail() -> dict:
    return json.loads((FIXTURES / "candidate_detail.json").read_text())


def _notes() -> list:
    return aifind.parse_notes(json.loads((FIXTURES / "candidate_notes.json").read_text()))


def _record() -> SourcedCandidate:
    record = aifind.parse_candidate_detail(_detail(), _notes(), host=HOST)
    assert record is not None
    return record


async def _existing(**fields) -> uuid.UUID:
    """The row the earlier operator import made: a name and the source id."""
    async with SessionLocal() as s:
        row = Candidate(
            tenant_id=TENANT, full_name="Erika Beispiel",
            external_source="aifind", external_id=EXT, **fields,
        )
        s.add(row)
        await s.commit()
        return row.id


async def _import(record: SourcedCandidate) -> dict:
    async with SessionLocal() as s:
        summary = await importer.import_export(
            s, tenant_id=TENANT, export=AtsExport(candidates=[record]), source="aifind"
        )
    return summary.as_dict()


# ── the parser ─────────────────────────────────────────────────────────────


def test_the_nested_detail_is_read() -> None:
    """Phone, career, roles and education were called "absent from the
    Candidate type". They are nested, and the app's own query has them."""
    c = _record()
    assert c.phone == "+49 170 0000002"  # the primary one, not the first
    assert c.linkedin_url == "https://www.linkedin.com/in/erika-beispiel-example"
    assert c.languages == ["Deutsch", "Englisch"]
    assert c.notice_period == "3 Monate zum Quartalsende"
    assert c.availability == "ab 01.03.2027"
    assert c.willing_to_relocate == "nein"
    assert (c.current_salary, c.salary_expectation) == (85000, 95000)
    assert c.total_years_experience == "11"
    assert c.motivation.startswith("Möchte mehr Verantwortung")
    assert c.work_history == [{
        "title": "Senior SAP Consultant", "company": "Muster Consulting GmbH",
        "location": "München", "start_date": "03/2019", "end_date": "",
        "highlights": ["S/4HANA-Migrationen im Mittelstand"],
    }]  # the empty role is dropped, not stored as a blank line
    assert c.education[0]["degree"] == "M.Sc. Wirtschaftsinformatik"
    assert c.education[0]["institution"] == "Beispiel-Universität"


def test_a_monthly_salary_is_not_turned_into_a_yearly_one() -> None:
    """×12 or ×13 is a guess about a contract nobody here has seen."""
    salary = {"currentAmount": 6000, "expectedAmount": "7.000", "period": "MONTH", "currency": "EUR"}
    assert aifind._annual(salary, "currentAmount") is None
    assert aifind._annual({**salary, "period": None}, "expectedAmount") == 7000
    assert aifind._annual({**salary, "period": None, "currency": "CHF"}, "currentAmount") is None


def test_languages_in_every_shape_the_field_may_take() -> None:
    assert aifind._languages("Deutsch, Englisch; Französisch") == ["Deutsch", "Englisch", "Französisch"]
    assert aifind._languages([{"language": "Englisch", "level": "C1"}, {"name": "Deutsch"}]) == [
        "Englisch (C1)", "Deutsch",
    ]
    assert aifind._languages(None) == []


def test_candidate_notes_keep_their_author_and_drop_the_blank_one() -> None:
    notes = _notes()
    assert [n.external_id for n in notes] == ["note-q-1", "note-n-2"]
    assert notes[0].category == "Candidate Qualification"
    assert notes[0].author == "Rita Recruiter"
    assert notes[1].author == "recruiter-2"  # no display name → the login name


def test_a_file_named_cv_is_a_cv_although_the_source_says_it_is_not() -> None:
    """The observed defect: `isCV: false` on "CV_….pdf"."""
    docs = {d.external_id: d for d in _record().documents}
    assert docs["att-cv-1"].kind == "cv"
    assert docs["att-cv-1"].content_type == "application/pdf"
    assert docs["att-zeugnis-1"].kind == "zeugnis"
    # Not fetched, but KEPT so the run can count it as skipped.
    assert docs["att-photo-1"].content_type is None


def test_a_file_on_another_host_is_never_followed() -> None:
    """The download carries the bearer token; it goes to the own instance only."""
    assert "att-elsewhere-1" not in {d.external_id for d in _record().documents}


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Lebenslauf_Max.pdf", "cv"),
        ("Resume 2025.docx", "cv"),
        ("max-cv.doc", "cv"),
        ("Kandidatenprofil.pdf", "cv"),
        ("Zeugnis_Firma.pdf", "zeugnis"),
        ("Arbeitszeugnis-und-Lebenslauf.pdf", "zeugnis"),
        ("Zertifikat_Scrum.pdf", "zertifikat"),
        ("Anschreiben.pdf", "sonstiges"),
        ("Recovery-Plan.pdf", "sonstiges"),  # "cv" inside a word is not a CV
    ],
)
def test_a_files_kind_comes_from_its_name(name: str, kind: str) -> None:
    assert aifind.classify_attachment(name) == kind


def test_a_lone_document_is_the_cv_whatever_it_is_called() -> None:
    one = [{"id": "a1", "name": "Bewerbung.pdf", "url": f"https://{HOST}/api/download/candidates/x/Bewerbung.pdf"}]
    assert [d.kind for d in aifind.parse_attachments(one, host=HOST)] == ["cv"]
    # Two unnamed files: the newest is the CV (ELI-104, "the newest CV for
    # each"); without dates the first listed wins. Exactly one CV either way.
    two = one + [{"id": "a2", "name": "Anschreiben.pdf", "url": f"https://{HOST}/api/download/candidates/x/A.pdf"}]
    assert [d.kind for d in aifind.parse_attachments(two, host=HOST)] == ["cv", "sonstiges"]
    # A lone photo is not a CV.
    photo = [{"id": "a3", "name": "Foto.jpg", "url": f"https://{HOST}/api/download/candidates/x/Foto.jpg"}]
    assert [d.kind for d in aifind.parse_attachments(photo, host=HOST)] == ["sonstiges"]


# ── the import: enrich, never duplicate, never overwrite ───────────────────


async def test_the_existing_candidate_is_enriched_not_duplicated() -> None:
    candidate_id = await _existing()
    summary = await _import(_record())
    assert summary["candidates_created"] == 0
    assert summary["candidates_updated"] == 1
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Candidate).where(Candidate.tenant_id == TENANT))).all()
    assert [r.id for r in rows] == [candidate_id]
    row = rows[0]
    assert row.phone == "+49 170 0000002"
    assert row.languages == ["Deutsch", "Englisch"]
    assert row.notice_period == "3 Monate zum Quartalsende"
    assert row.salary_expectation == 95000
    assert row.work_history[0]["company"] == "Muster Consulting GmbH"
    assert row.education[0]["institution"] == "Beispiel-Universität"
    assert row.linkedin_url.endswith("erika-beispiel-example")


async def test_a_value_the_recruiter_set_is_never_overwritten() -> None:
    await _existing(
        phone="+49 30 1111111", current_title="Teamleiterin SAP", email="neu@example.test",
        skills=["ABAP"],
    )
    await _import(_record())
    async with SessionLocal() as s:
        row = await s.scalar(select(Candidate).where(Candidate.external_id == EXT))
    assert row.phone == "+49 30 1111111"
    assert row.current_title == "Teamleiterin SAP"
    assert row.email == "neu@example.test"
    assert row.skills == ["ABAP"]
    # …while what was empty is filled.
    assert row.notice_period == "3 Monate zum Quartalsende"


async def test_candidate_notes_are_imported_once() -> None:
    candidate_id = await _existing()
    first = await _import(_record())
    second = await _import(_record())
    assert (first["candidate_notes_created"], second["candidate_notes_created"]) == (2, 0)
    async with SessionLocal() as s:
        notes = (await s.scalars(
            select(ManagerInteraction).where(ManagerInteraction.candidate_id == candidate_id)
            .order_by(ManagerInteraction.occurred_at)
        )).all()
    assert [n.external_id for n in notes] == ["note-q-1", "note-n-2"]
    q = notes[0]
    assert q.manager_id is None
    assert q.interaction_type == "Candidate Qualification"  # the raw spelling
    assert q.actor_name == "Rita Recruiter" and q.actor_user_id is None
    assert q.occurred_at.year == 2026 and q.occurred_at.month == 5
    assert q.summary.startswith("Qualifikationsgespräch")


async def test_a_deleted_candidate_gets_neither_notes_nor_files() -> None:
    import datetime as dt

    await _existing(archived_at=dt.datetime.now(dt.UTC))
    summary = await _import(_record())
    assert summary["candidates_archived"] == 1
    assert summary["candidate_notes_created"] == 0
    async with SessionLocal() as s:
        todo, plan = await files.plan(
            s, tenant_id=TENANT, export=AtsExport(candidates=[_record()]), source="aifind"
        )
        assert await s.scalar(select(func.count()).select_from(ManagerInteraction)) == 0
    assert todo == [] and plan.documents_without_candidate == 3


# ── files: stored once, within a budget ─────────────────────────────────────


class FakeFiles:
    """A connector's file half, offline. Records what it was asked for."""

    def __init__(self, content: bytes = PDF) -> None:
        self.content = content
        self.asked: list[str] = []

    async def iter_documents(self, credentials, documents):
        for doc in documents:
            self.asked.append(doc.external_id)
            if doc.content_type is None:
                yield FetchedDocument(document=doc, skipped="type")
            else:
                yield FetchedDocument(document=doc, content=self.content, content_type=doc.content_type)


async def _files(connector, **budget) -> files.DocumentSummary:
    return await files.import_documents(
        SessionLocal, tenant_id=TENANT, connector=connector,
        credentials=Credentials(username="u", secret="p"),
        export=AtsExport(candidates=[_record()]), source="aifind", **budget,
    )


async def test_the_files_land_on_the_candidate_and_a_rerun_downloads_nothing() -> None:
    assert isinstance(FakeFiles(), DocumentSource)
    candidate_id = await _existing()
    connector = FakeFiles()
    first = await _files(connector)
    assert (first.documents_stored, first.cvs_stored) == (2, 1)
    assert first.skipped == {"type": 1}
    assert first.documents_bytes == 2 * len(PDF)
    async with SessionLocal() as s:
        docs = (await s.scalars(select(CandidateDocument).order_by(CandidateDocument.filename))).all()
    assert [(d.kind, d.candidate_id, d.external_source) for d in docs] == [
        ("zeugnis", candidate_id, "aifind"), ("cv", candidate_id, "aifind"),
    ]

    connector.asked.clear()
    second = await _files(connector)
    assert second.documents_stored == 0 and second.documents_existing == 2
    # The photo is asked for again (and skipped again); the stored ones are not.
    assert connector.asked == ["att-photo-1"]


async def test_the_run_stops_at_its_byte_budget_and_the_next_one_continues() -> None:
    await _existing()
    first = await _files(FakeFiles(), budget_bytes=len(PDF) + 1)
    assert first.documents_stored == 1
    assert first.stopped == "budget" and first.documents_left == 2
    second = await _files(FakeFiles(), budget_bytes=10 * len(PDF))
    assert second.documents_existing == 1 and second.documents_stored == 1
    assert second.stopped is None


async def test_the_list_says_who_has_a_cv() -> None:
    from app.main import app as fastapi_app

    with_cv = await _existing()
    async with SessionLocal() as s:
        s.add(Candidate(tenant_id=TENANT, full_name="Ohne Lebenslauf"))
        await s.commit()
    await _files(FakeFiles())
    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://t") as client:
        rows = (await client.get("/api/v1/candidates")).json()
        one = (await client.get(f"/api/v1/candidates/{with_cv}")).json()
    marks = {r["full_name"]: r["has_cv"] for r in rows}
    assert marks == {"Erika Beispiel": True, "Ohne Lebenslauf": False}
    assert one["has_cv"] is None  # not asked outside the list — not "no CV"


# ── the download itself ─────────────────────────────────────────────────────


def _transport(routes: dict[str, httpx.Response], seen: list) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return routes.get(str(request.url), httpx.Response(404))
    return httpx.MockTransport(handler)


def _doc(name: str, **kw):
    url = f"https://{HOST}/api/download/candidates/{EXT}/{name}"
    return aifind.parse_attachments([{"id": name, "name": name, "url": url, **kw}], host=HOST)[0]


async def test_a_page_served_instead_of_the_file_is_not_stored() -> None:
    cv, other, big = _doc("CV.pdf"), _doc("Zeugnis.pdf"), _doc("Zertifikat.pdf")
    seen: list = []
    routes = {
        cv.url: httpx.Response(200, content=PDF),
        other.url: httpx.Response(200, content=b"<!doctype html><title>Login</title>"),
        big.url: httpx.Response(200, content=b"%PDF" + b"0" * (aifind.MAX_FILE_BYTES + 1)),
    }
    async with httpx.AsyncClient(transport=_transport(routes, seen)) as client:
        got = [f async for f in aifind.download_documents(client, "tok", [cv, other, big], pause=0)]
    assert [f.skipped for f in got] == [None, "content_mismatch", "too_large"]
    assert got[0].content == PDF
    assert all(auth == "Bearer tok" for _, auth in seen)


async def test_an_expired_token_is_renewed_once() -> None:
    cv = _doc("CV.pdf")
    tokens = iter(["fresh"])

    async def login(_client):
        return next(tokens)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer fresh":
            return httpx.Response(200, content=PDF)
        return httpx.Response(401)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = aifind._Auth(client, login=login)
        auth.token = "stale"
        got = [f async for f in aifind.download_documents(client, auth, [cv], pause=0)]
    assert got[0].content == PDF and auth.generation == 1


async def test_a_missing_file_is_a_counted_reason_not_the_end_of_the_run() -> None:
    gone, cv = _doc("CV-alt.pdf"), _doc("CV.pdf")
    seen: list = []
    routes = {cv.url: httpx.Response(200, content=PDF)}
    async with httpx.AsyncClient(transport=_transport(routes, seen)) as client:
        got = [f async for f in aifind.download_documents(client, "tok", [gone, cv], pause=0)]
    assert [f.skipped for f in got] == ["http_404", None]


# ── the requested run, end to end ───────────────────────────────────────────


class FakeAiFind(FakeFiles):
    key = "aifind"
    label = "fake"
    hint = ""
    mode = "pull"
    needs = ("username", "secret")

    async def fetch(self, credentials, *, with_details=True):
        return AtsExport(candidates=[_record()])


async def test_a_successful_requested_run_is_recorded(monkeypatch) -> None:
    """No test had ever run a SUCCESSFUL import through the runner — and the
    summary it stored was a dataclass in a JSON column, so every successful
    run would have failed at its very last step."""
    from app.domain.atsimport import factory
    from app.domain.tenantsources import runner, service
    from app.domain.tenantsources.models import TenantSource
    from app.domain.tenantsources.schemas import TenantSourceWrite

    monkeypatch.setattr(secrets.settings, "secret_key", Fernet.generate_key().decode())
    secrets.reset_cache()
    fake = FakeAiFind()
    monkeypatch.setattr(factory, "get_connector", lambda kind: fake)
    await _existing()
    async with SessionLocal() as s:
        row = await service.upsert_source(
            s, tenant_id=TENANT, kind="aifind",
            data=TenantSourceWrite(username="r@example.test", secret="pw", config={"realm": "muster", "host": HOST}),
        )
        await service.request_import(s, tenant_id=TENANT, kind="aifind")

    result = await runner.run_pending()
    secrets.reset_cache()
    assert result["ok"] == 1, result
    summary = result["results"][0]["summary"]
    assert summary["candidates_updated"] == 1
    assert summary["candidate_notes_created"] == 2
    assert summary["documents_stored"] == 2 and summary["cvs_stored"] == 1
    assert summary["documents_skipped_type"] == 1
    async with SessionLocal() as s:
        stored = await s.get(TenantSource, row.id)
    assert stored.import_requested_at is None  # done — nothing re-runs on its own
    assert stored.last_result["documents_stored"] == 2
