"""ELI-104: one person, one candidate record.

After the aiFind migration a workspace held the same person two or three
times: the copy without a CV made the
„ohne CV“ filter lie, and notes and files were split across the copies.

What must hold:
  * two records are the SAME person only when the name agrees (case, accents,
    word order ignored) AND they share an e-mail or a phone number. A shared
    e-mail alone is not enough — a recruiter's own address sits on several
    different people; the same name alone is not enough either ("Deleted
    User" ×3 are three people);
  * the kept record is the one with a CV, then the most files, then the most
    complete one;
  * EVERY reference to the duplicate moves: files, notes, processes,
    interviews, follow-ups, notices, match receipts, evidence;
  * the kept record's values win; its empty fields are filled from the
    duplicate; the duplicate's import identity is remembered on it;
  * the duplicate row is deleted — NOT archived: archiving starts the
    6-month erasure, and erasing a duplicate would put the real person's
    e-mail on the suppression list;
  * a receipt records it, on both ids, without a name.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.candidates import merge
from app.domain.candidates.models import Candidate
from app.domain.documents.models import CandidateDocument
from app.domain.managers.models import ManagerInteraction
from app.domain.verification.models import Receipt

T = settings.default_tenant_id


async def _cand(name: str, *, email=None, phone=None, ext=None, **kw) -> uuid.UUID:
    async with SessionLocal() as s:
        c = Candidate(tenant_id=T, full_name=name, email=email, phone=phone,
                      external_source="aifind" if ext else None, external_id=ext, **kw)
        s.add(c)
        await s.commit()
        return c.id


async def _doc(cid: uuid.UUID, kind: str = "cv", name: str = "cv.pdf") -> None:
    async with SessionLocal() as s:
        s.add(CandidateDocument(tenant_id=T, candidate_id=cid, kind=kind, filename=name,
                                content_type="application/pdf", byte_size=3, content=b"pdf"))
        await s.commit()


async def _note(cid: uuid.UUID, text: str) -> None:
    import datetime as dt

    async with SessionLocal() as s:
        s.add(ManagerInteraction(tenant_id=T, candidate_id=cid, interaction_type="note",
                                 occurred_at=dt.datetime.now(dt.UTC), summary=text))
        await s.commit()


async def _groups() -> list[merge.DuplicateGroup]:
    async with SessionLocal() as s:
        return await merge.find_duplicates(s, tenant_id=T)


# --- who is the same person ------------------------------------------------


async def test_same_name_and_same_email_is_one_person_case_and_accents_ignored() -> None:
    a = await _cand("Jürgen Öztürk", email="juergen.oeztuerk@example.org")
    b = await _cand("JÜRGEN ÖZTÜRK", email="Juergen.Oeztuerk@Example.org ")
    [g] = await _groups()
    assert {g.keep, *g.remove} == {a, b}


async def test_same_name_and_same_phone_is_one_person_whatever_the_format() -> None:
    a = await _cand("Anna Beispiel", email="anna@example.org", phone="+4915100000001")
    b = await _cand("Anna Beispiel", email="015100000001")  # the phone, typed into e-mail
    [g] = await _groups()
    assert {g.keep, *g.remove} == {a, b}


async def test_word_order_does_not_matter() -> None:
    a = await _cand("Muster Max", email="max.muster@example.org")
    b = await _cand("Max Muster", email="max.muster@example.org")
    [g] = await _groups()
    assert {g.keep, *g.remove} == {a, b}


async def test_a_shared_email_with_different_names_is_not_a_duplicate() -> None:
    await _cand("Paula Probe", email="recruiter@agency.example")
    await _cand("Otto Test", email="recruiter@agency.example")
    assert await _groups() == []


async def test_the_same_name_without_a_shared_contact_is_not_merged() -> None:
    await _cand("Deleted User")
    await _cand("Deleted User")
    await _cand("Karl Gleich", email="karl@example.org", phone="+4991100000002")
    await _cand("Karl Gleich", email="other@example.org", phone="+4917700000003")
    assert await _groups() == []
    async with SessionLocal() as s:
        same_names = await merge.same_name_only(s, tenant_id=T)
    assert sorted(same_names) == ["Deleted User", "Karl Gleich"]


async def test_three_copies_become_one_group_and_the_one_with_a_cv_is_kept() -> None:
    a = await _cand("Ute Drei", email="ute@example.org", completeness_score=0.85)
    b = await _cand("Ute Drei", email="ute@example.org", completeness_score=0.77)
    c = await _cand("Ute Drei", email="ute@example.org", completeness_score=0.5)
    await _doc(c)
    [g] = await _groups()
    assert g.keep == c
    assert set(g.remove) == {a, b}


async def test_without_a_cv_more_files_then_completeness_decide() -> None:
    await _cand("Lena Zwei", email="lena@example.org", completeness_score=0.9)
    b = await _cand("Lena Zwei", email="lena@example.org", completeness_score=0.2)
    await _doc(b, kind="zeugnis", name="z.pdf")
    [g] = await _groups()
    assert g.keep == b
    c = await _cand("Nils Vier", email="nils@example.org", completeness_score=0.3)
    d = await _cand("Nils Vier", email="nils@example.org", completeness_score=0.8)
    [_, g2] = sorted(await _groups(), key=lambda x: x.name)
    assert g2.keep == d and g2.remove == [c]


async def test_archived_candidates_are_left_alone() -> None:
    import datetime as dt

    await _cand("Mia Fünf", email="mia@example.org")
    await _cand("Mia Fünf", email="mia@example.org", archived_at=dt.datetime.now(dt.UTC))
    assert await _groups() == []


# --- the merge ---------------------------------------------------------------


def test_the_merge_knows_every_foreign_key_to_a_candidate() -> None:
    from app.core.database import Base
    from app.domain import registry  # noqa: F401 — every table on Base

    found = {
        f"{table.name}.{fk.parent.name}"
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table.name == "candidates"
    }
    assert found == set(merge.REPOINTED)


async def test_merge_moves_files_and_notes_fills_empty_fields_and_deletes_the_copy() -> None:
    keep = await _cand("Dora Sechs", email="dora@example.org", ext="af-1",
                       current_title="Lead Engineer")
    dup = await _cand("Dora Sechs", email="dora@example.org", ext="af-2",
                      current_title="Engineer", city="München", phone="+4915100000000")
    await _doc(keep)
    await _doc(dup, kind="zeugnis", name="z.pdf")
    await _note(dup, "Telefonat: wechselbereit")

    async with SessionLocal() as s:
        await merge.merge(s, tenant_id=T, source_id=dup, target_id=keep, actor="Dedup")

    async with SessionLocal() as s:
        assert await s.get(Candidate, dup) is None
        kept = await s.get(Candidate, keep)
        assert kept.current_title == "Lead Engineer"  # the kept value wins
        assert kept.city == "München" and kept.phone == "+4915100000000"  # filled
        # The API reads `merged_identities` as `list[str]` ("source:id", the
        # erasure's import-id format). A dict here 500'd the whole list.
        assert kept.merged_identities == ["aifind:af-2"]
        from app.domain.candidates.schemas import CandidateRead

        assert CandidateRead.model_validate(kept).merged_identities == ["aifind:af-2"]
        assert await s.scalar(select(func.count()).where(CandidateDocument.candidate_id == keep)) == 2
        assert await s.scalar(select(func.count()).where(ManagerInteraction.candidate_id == keep)) == 1
        receipts = (await s.scalars(select(Receipt).where(Receipt.subject_id == str(dup)))).all()
    assert receipts, "the duplicate's history must say where it went"
    assert "Dora" not in str([r.payload for r in receipts]) + str([r.summary for r in receipts])


async def test_merge_all_runs_every_group_and_reports() -> None:
    for _ in range(3):
        await _cand("Ute Drei", email="ute@example.org")
    await _cand("Moritz Sieben", email="moritz@example.org")
    await _cand("Moritz Sieben", email="moritz@example.org")
    async with SessionLocal() as s:
        report = await merge.merge_all(s, tenant_id=T, actor="Dedup")
    assert report == {"groups": 2, "removed": 3}
    async with SessionLocal() as s:
        assert await s.scalar(select(func.count(Candidate.id))) == 2
    assert await _groups() == []


def test_migration_0091_turns_stored_merge_objects_into_import_ids() -> None:
    """Production, 2026-12-04: the first dedup run wrote objects; every
    `GET /candidates` answered 500. 0091 rewrites them in place."""
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).parents[1] / "migrations/versions/0091_candidate_merged_identities_strings.py"
    spec = importlib.util.spec_from_file_location("m0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.as_import_ids([
        {"id": "x", "source": "aifind", "external_id": "af-9", "merged_at": "2026-12-04T18:00:00+00:00"},
        {"id": "y", "source": None, "external_id": None, "merged_at": "2026-12-04T18:00:00+00:00"},
        "aifind:af-1",
        {"id": "z", "source": "aifind", "external_id": "af-9"},
    ]) == ["aifind:af-9", "aifind:af-1"]
    assert mod.as_import_ids(None) == []
