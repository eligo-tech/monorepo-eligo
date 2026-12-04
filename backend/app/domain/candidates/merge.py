"""ELI-104: one person, one candidate record — find and merge duplicates.

The aiFind migration left the same person in a workspace two or three times.
`find_duplicates` names them; `merge` folds one copy into the record that is
kept, in ONE transaction, and deletes the copy. Business layer, no FastAPI;
run by `scripts/dedup_candidates.py` (an operator command, owner-approved).

Same person — deliberately narrow, because merging two different people is
far worse than leaving a duplicate:
  * the name agrees (case, accents, word order ignored), AND
  * they share an e-mail address or a phone number (last 9 digits, so
    "+49 151…" and "0151…" agree).
Same name with no shared contact is reported (`same_name_only`), never merged.

Which record is kept: the one with a CV, then the most files, then the most
complete, then the oldest.

Every reference to a candidate, and what happens to it (`REPOINTED`, checked
against the models by `tests/test_candidate_dedup.py`): files, notes, processes,
interviews, follow-ups, notices and match receipts are re-pointed; evidence
(`enrichment_records` naming the copy) too, so the kept record carries its
whole history and an erasure of the person finds all of it. Receipts are
append-only and stay; the merge's own receipts name both ids.

The copy is DELETED, not archived: archiving starts the 6-month erasure, and
erasing a copy would put the real person's e-mail on the suppression list.
Its import identity goes into `merged_identities` on the kept record.
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
import uuid

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.candidates.models import Candidate
from app.domain.common.enums import ConfidenceSource, ReceiptAction, WorkPermitStatus

AGENT = "candidate_dedup"

#: Every foreign key to `candidates.id`, each re-pointed by `merge`.
REPOINTED = (
    "applications.candidate_id",
    "candidate_documents.candidate_id",
    "candidate_notices.candidate_id",
    "follow_ups.candidate_id",
    "interviews.candidate_id",
    "manager_interactions.candidate_id",
    "match_receipts.candidate_id",
)

#: Never copied from the copy onto the kept record.
_NOT_FILLED = {
    "id", "tenant_id", "created_at", "updated_at", "full_name", "external_id",
    "external_source", "merged_identities", "embedding", "verification_score",
    "completeness_score", "archived_at", "archived_by_user_id", "archived_by_name",
    "salary_currency", "work_permit",
}


@dataclasses.dataclass
class DuplicateGroup:
    name: str
    keep: uuid.UUID
    remove: list[uuid.UUID]


# --- who is the same person ------------------------------------------------


def name_key(name: str | None) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKD", (name or "").replace("ß", "ss"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    return tuple(sorted(t for t in re.split(r"[^a-z0-9]+", text) if t))


def _email_key(value: str | None) -> str | None:
    text = (value or "").strip().lower()
    return text if "@" in text else None


def _phone_key(value: str | None) -> str | None:
    digits = re.sub(r"\D", "", value or "")
    return digits[-9:] if len(digits) >= 9 else None


def _contacts(c: Candidate) -> set[str]:
    keys = {f"e:{k}" for k in [_email_key(c.email)] if k}
    # A phone typed into the e-mail field still identifies the person.
    for raw in (c.phone, None if _email_key(c.email) else c.email):
        if (k := _phone_key(raw)):
            keys.add(f"p:{k}")
    return keys


async def _live(session: AsyncSession, tenant_id: uuid.UUID) -> list[Candidate]:
    return list(
        (
            await session.scalars(
                select(Candidate)
                .where(Candidate.tenant_id == tenant_id, Candidate.archived_at.is_(None))
                .order_by(Candidate.created_at, Candidate.id)
            )
        ).all()
    )


def _clusters(people: list[Candidate]) -> list[list[Candidate]]:
    """Within one name: union records that share a contact."""
    parent = list(range(len(people)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: dict[str, int] = {}
    for i, person in enumerate(people):
        for key in _contacts(person):
            if key in seen:
                parent[root(i)] = root(seen[key])
            else:
                seen[key] = i
    out: dict[int, list[Candidate]] = {}
    for i, person in enumerate(people):
        out.setdefault(root(i), []).append(person)
    return [group for group in out.values() if len(group) > 1]


async def _doc_counts(session: AsyncSession, tenant_id: uuid.UUID) -> dict[uuid.UUID, tuple[int, int]]:
    from app.domain.documents.models import CandidateDocument

    rows = (
        await session.execute(
            select(
                CandidateDocument.candidate_id,
                func.sum(case((CandidateDocument.kind == "cv", 1), else_=0)),
                func.count(CandidateDocument.id),
            )
            .where(CandidateDocument.tenant_id == tenant_id)
            .group_by(CandidateDocument.candidate_id)
        )
    ).all()
    return {cid: (int(cvs or 0), int(n)) for cid, cvs, n in rows}


async def find_duplicates(session: AsyncSession, *, tenant_id: uuid.UUID) -> list[DuplicateGroup]:
    people = await _live(session, tenant_id)
    by_name: dict[tuple[str, ...], list[Candidate]] = {}
    for person in people:
        if (key := name_key(person.full_name)):
            by_name.setdefault(key, []).append(person)
    docs = await _doc_counts(session, tenant_id)
    order = {p.id: i for i, p in enumerate(people)}

    def rank(c: Candidate) -> tuple:
        cvs, files = docs.get(c.id, (0, 0))
        return (cvs > 0, files, c.completeness_score or 0.0, -order[c.id])

    groups = []
    for same in by_name.values():
        for cluster in _clusters(same):
            keep = max(cluster, key=rank)
            groups.append(
                DuplicateGroup(
                    name=keep.full_name,
                    keep=keep.id,
                    remove=[c.id for c in cluster if c.id != keep.id],
                )
            )
    return sorted(groups, key=lambda g: name_key(g.name))


async def same_name_only(session: AsyncSession, *, tenant_id: uuid.UUID) -> list[str]:
    """Names held more than once that are NOT merged — no shared contact.
    For a person to look at; whether they are one person is their call."""
    people = await _live(session, tenant_id)
    by_name: dict[tuple[str, ...], list[Candidate]] = {}
    for person in people:
        if (key := name_key(person.full_name)):
            by_name.setdefault(key, []).append(person)
    out = []
    for same in by_name.values():
        if len(same) < 2:
            continue
        merged = sum(len(c) - 1 for c in _clusters(same))
        if len(same) - merged > 1:
            out.append(same[0].full_name)
    return sorted(out)


# --- the merge ---------------------------------------------------------------


def _empty(value: object) -> bool:
    return value is None or value == [] or value == {} or (isinstance(value, str) and not value.strip())


def _fills(source: Candidate, target: Candidate) -> dict[str, object]:
    out: dict[str, object] = {}
    for column in Candidate.__table__.columns:
        name = column.key
        if name in _NOT_FILLED:
            continue
        if _empty(getattr(target, name, None)) and not _empty(getattr(source, name, None)):
            out[name] = getattr(source, name)
    if target.work_permit in (None, WorkPermitStatus.UNKNOWN, "unknown") and source.work_permit not in (
        None, WorkPermitStatus.UNKNOWN, "unknown"
    ):
        out["work_permit"] = source.work_permit
    return out


def _identity(source: Candidate) -> list[str]:
    """The copy's import id, as `merged_identities` holds it everywhere:
    "source:id" — `list[str]` in the API and the erasure's import-id format
    (`erasure.service._import_ids`). An object here 500'd the whole
    candidate list (ELI-107). A copy created in Eligo has no import id; the
    receipt records where it went."""
    if source.external_source and source.external_id:
        return [f"{source.external_source}:{source.external_id}"]
    return []


def _models() -> dict[str, type]:
    from app.domain.documents.models import CandidateDocument
    from app.domain.followups.models import FollowUp
    from app.domain.interviews.models import Interview
    from app.domain.managers.models import ManagerInteraction
    from app.domain.matching.models import MatchReceipt
    from app.domain.notices.models import CandidateNotice
    from app.domain.pipeline.models import Application

    return {
        "applications": Application,
        "candidate_documents": CandidateDocument,
        "candidate_notices": CandidateNotice,
        "follow_ups": FollowUp,
        "interviews": Interview,
        "manager_interactions": ManagerInteraction,
        "match_receipts": MatchReceipt,
    }


async def merge(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    actor: str | None,
) -> Candidate:
    """Fold `source_id` into `target_id` and delete the source. One
    transaction: everything moved and the copy is gone, or nothing changed."""
    from app.domain.candidates.service import completeness
    from app.domain.verification import service as verification
    from app.domain.verification.models import EnrichmentRecord
    from app.domain.verification.schemas import ProposedChange

    if source_id == target_id:
        raise ValueError("a candidate cannot be merged into itself")
    try:
        rows = {
            c.id: c
            for c in (
                await session.scalars(
                    select(Candidate)
                    .where(Candidate.tenant_id == tenant_id, Candidate.id.in_([source_id, target_id]))
                    .order_by(Candidate.id)
                    .with_for_update()
                )
            ).all()
        }
        if source_id not in rows or target_id not in rows:
            raise LookupError("candidate not found")
        source, target = rows[source_id], rows[target_id]
        fills = _fills(source, target)
        models = _models()

        async def _apply(_session: AsyncSession, _change: ProposedChange) -> None:
            for model in models.values():
                await _session.execute(
                    update(model)
                    .where(model.tenant_id == tenant_id, model.candidate_id == source.id)
                    .values(candidate_id=target.id)
                    .execution_options(synchronize_session=False)
                )
            await _session.execute(
                update(EnrichmentRecord)
                .where(
                    EnrichmentRecord.tenant_id == tenant_id,
                    EnrichmentRecord.entity_type == "candidate",
                    EnrichmentRecord.entity_id == source.id,
                )
                .values(entity_id=target.id)
                .execution_options(synchronize_session=False)
            )
            for column, value in fills.items():
                setattr(target, column, value)
            target.merged_identities = [
                *(target.merged_identities or []),
                *_identity(source),
                *(source.merged_identities or []),
            ]
            target.completeness_score = completeness(target)
            await _session.delete(source)
            await _session.flush()

        result = await verification.verify_and_commit(
            session,
            change=ProposedChange(
                tenant_id=tenant_id,
                entity_type="candidate",
                entity_id=target.id,
                field="merged_from",
                proposed_value=str(source.id),
                source=ConfidenceSource.HUMAN_VERIFIED,
                # Field names only — no person's name or contact.
                source_detail="Dublette zusammengeführt"
                + (f"; ergänzt: {', '.join(sorted(fills))}" if fills else ""),
                confidence=1.0,
            ),
            agent=AGENT,
            apply_hook=_apply,
            actor=actor,
        )
        if not result.committed:
            raise RuntimeError(f"merge not committed: {result.reason}")
        payload: dict = {"merged_into": str(target.id), "record_id": str(result.record.id)}
        if actor:
            payload["actor"] = actor
        await verification.append_receipt(
            session,
            tenant_id=tenant_id,
            agent=AGENT,
            action=ReceiptAction.WRITE,
            subject_type="candidate",
            subject_id=str(source_id),
            verified=True,
            summary="merged into candidate",
            payload=payload,
        )
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    await session.refresh(target)
    return target


async def merge_all(session: AsyncSession, *, tenant_id: uuid.UUID, actor: str | None) -> dict[str, int]:
    groups = await find_duplicates(session, tenant_id=tenant_id)
    removed = 0
    for group in groups:
        for dup in group.remove:
            await merge(session, tenant_id=tenant_id, source_id=dup, target_id=group.keep, actor=actor)
            removed += 1
    return {"groups": len(groups), "removed": removed}
