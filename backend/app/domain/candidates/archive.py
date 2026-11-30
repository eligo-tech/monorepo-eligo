"""ELI-72: "Kandidat löschen" — archive now, erase within 180 days.

To the user it IS deleting. The product owner decided against a second
concept ("archive" next to "delete"): the person disappears from Eligo at
once, and the record that still exists for up to 180 days is invisible —
every list, search, picker, match and process view filters on
`live()` / `not_archived()`, and a read by id answers 404.

* `archive_candidate` — admin only (ELI-27, the router's
  `require_admin_to_delete`). Sets `archived_at` once; a second archive
  keeps the first date so the 180 days cannot restart. Through
  `verify_and_commit`, whose receipts name the field and the record ids —
  never the person, never the admin (`archived_by_*` holds who did it).
* `restore_candidate` — admin only, API only, no UI: for a mistake.
* `purge_expired` / `purge_all_workspaces` — the daily operator job keeps the
  promise through the EXISTING Art. 17 erasure (`erasure.erase_candidate`),
  suppression fingerprint included. Without `ELIGO_SUPPRESSION_KEY` it raises
  `erasure.NotConfigured` before touching anybody: a promise that lapses
  quietly is worse than a red job.

An immediate, permanent erasure because the person asked (Art. 17) is still
`POST /erasure/candidates/{id}` — the checkbox in the same dialog.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.candidates.models import Candidate

logger = logging.getLogger(__name__)

#: "spätestens nach 6 Monaten endgültig gelöscht" — the dialog's promise.
RETENTION = dt.timedelta(days=180)
#: Without the key the daily run stays green until a deletion is this close,
#: then goes red: a month's notice, instead of half a year of red runs nobody
#: reads by the time one matters.
KEY_WARNING = dt.timedelta(days=30)


class Archived(Exception):
    """Creating, by hand or from a CV, someone this workspace deleted (ELI-72).
    Carries the date — never the address the caller typed."""

    def __init__(self, archived_at: dt.datetime) -> None:
        super().__init__(f"deleted on {archived_at.date().isoformat()}")
        self.archived_at = archived_at


# --- the filters every read path uses ---------------------------------------


def live() -> ColumnElement[bool]:
    """WHERE clause: the candidate row is not archived."""
    return Candidate.archived_at.is_(None)


def archived_ids(tenant_id: uuid.UUID):  # noqa: ANN201 — a Select
    """Subquery: this workspace's archived candidates."""
    return select(Candidate.id).where(
        Candidate.tenant_id == tenant_id, Candidate.archived_at.is_not(None)
    )


def not_archived(column, tenant_id: uuid.UUID) -> ColumnElement[bool]:  # noqa: ANN001
    """WHERE clause for a row that points at a candidate (process, follow-up,
    note, …): keep it unless that candidate is archived. A NULL pointer is
    kept — `NOT IN` alone would drop it."""
    return or_(column.is_(None), column.not_in(archived_ids(tenant_id)))


async def archived_by_email(
    session: AsyncSession, *, tenant_id: uuid.UUID, email: str | None
) -> Candidate | None:
    """The archived candidate with this address, if any (case-insensitive)."""
    if not email or not email.strip():
        return None
    from sqlalchemy import func

    return await session.scalar(
        select(Candidate).where(
            Candidate.tenant_id == tenant_id,
            Candidate.archived_at.is_not(None),
            func.lower(Candidate.email) == email.strip().lower(),
        ).limit(1)
    )


# --- archive / restore -------------------------------------------------------


async def _any(session: AsyncSession, tenant_id: uuid.UUID, candidate_id: uuid.UUID) -> Candidate | None:
    return await session.scalar(
        select(Candidate).where(Candidate.tenant_id == tenant_id, Candidate.id == candidate_id)
    )


async def _commit_mark(
    session: AsyncSession, candidate: Candidate, value: dt.datetime | None,
    user_id: str | None, name: str | None,
) -> None:
    from app.domain.common.enums import ConfidenceSource
    from app.domain.verification import service as verification
    from app.domain.verification.schemas import ProposedChange

    change = ProposedChange(
        tenant_id=candidate.tenant_id, entity_type="candidate", entity_id=candidate.id,
        field="archived_at", proposed_value=value.isoformat() if value else None,
        source=ConfidenceSource.HUMAN_VERIFIED,
        source_detail="Kandidat gelöscht (ELI-72)" if value else "Löschung rückgängig (ELI-72)",
        confidence=1.0,
    )

    async def _apply(_s: AsyncSession, _c: ProposedChange) -> None:
        candidate.archived_at = value
        candidate.archived_by_user_id = user_id
        candidate.archived_by_name = name

    # No `actor`: it would write the admin's name into the receipt payload,
    # and the ledger holds references only. Who did it is on the row.
    await verification.verify_and_commit(
        session, change=change, agent="recruiter_delete", apply_hook=_apply,
    )


async def archive_candidate(
    session: AsyncSession, *, tenant_id: uuid.UUID, candidate_id: uuid.UUID,
    actor_user_id: str | None, actor_name: str | None,
) -> Candidate | None:
    """Delete (archive) one candidate. None when not in this workspace.
    Already archived → unchanged: the first date stands."""
    candidate = await _any(session, tenant_id, candidate_id)
    if candidate is None:
        return None
    if candidate.archived_at is None:
        await _commit_mark(session, candidate, dt.datetime.now(dt.UTC), actor_user_id, actor_name)
        await session.commit()
        await session.refresh(candidate)
    return candidate


async def restore_candidate(
    session: AsyncSession, *, tenant_id: uuid.UUID, candidate_id: uuid.UUID,
) -> Candidate | None:
    """Undo an archive made by mistake. API only — there is no button."""
    candidate = await _any(session, tenant_id, candidate_id)
    if candidate is None:
        return None
    if candidate.archived_at is not None:
        await _commit_mark(session, candidate, None, None, None)
        await session.commit()
        await session.refresh(candidate)
    return candidate


# --- the 180-day purge -------------------------------------------------------


async def purge_expired(
    session: AsyncSession, *, tenant_id: uuid.UUID, now: dt.datetime | None = None,
) -> dict[str, int]:
    """Erase every candidate of this workspace archived more than 180 days ago.

    Through `erasure.erase_candidate`, so it is the same erasure as Art. 17:
    rows, receipts blacked out, request logged (reason `retention`, executed
    by nobody — the job), fingerprints written. Raises
    `erasure.NotConfigured` BEFORE anything is touched when the key is
    missing. The caller commits.
    """
    from app.domain.erasure import service as erasure

    erasure._key()  # refuse before touching anything — never erase unfingerprinted
    cutoff = (now or dt.datetime.now(dt.UTC)) - RETENTION
    due = (
        await session.execute(
            select(Candidate.id, Candidate.full_name, Candidate.archived_at).where(
                Candidate.tenant_id == tenant_id,
                Candidate.archived_at.is_not(None),
                Candidate.archived_at < cutoff,
            )
        )
    ).all()
    for candidate_id, full_name, archived_at in due:
        await erasure.erase_candidate(
            session, tenant_id=tenant_id, candidate_id=candidate_id,
            confirm_name=full_name, reason="retention",
            requested_on=archived_at.date(), actor_user_id=None, actor_name=None,
        )
    return {"erased": len(due)}


async def purge_all_workspaces() -> dict[str, int]:
    """`purge_expired` for every workspace, each in its own session pinned to
    it, so the erasure runs under that workspace's RLS like any other.

    The workspaces come from `tenants` (readable by every role), not from
    `candidates`: the operator request is pinned to the ingest token's
    workspace, and under RLS a list of candidates would hold that one only
    (`companies.market.link_all_workspaces`, #256). The key is checked first,
    so a missing key fails the whole run before anyone is erased — red once a
    deletion is due within 30 days, green with `key_missing` before that.
    """
    from app.core.database import SessionLocal, current_tenant_var
    from app.domain.erasure import service as erasure
    from app.domain.tenants.models import Tenant

    async with SessionLocal() as session:
        tenants = (await session.scalars(select(Tenant.id))).all()
    try:
        erasure._key()
    except erasure.NotConfigured:
        # Never erase without the fingerprint. Red only once a deletion is
        # due within KEY_WARNING; before that, green with `key_missing` so
        # the workflow prints a warning every day instead of an error.
        soon = dt.datetime.now(dt.UTC) - (RETENTION - KEY_WARNING)
        due = 0
        for tenant_id in tenants:
            token = current_tenant_var.set(str(tenant_id))
            try:
                async with SessionLocal() as session:
                    due += await session.scalar(
                        select(func.count(Candidate.id)).where(
                            Candidate.tenant_id == tenant_id,
                            Candidate.archived_at.is_not(None),
                            Candidate.archived_at < soon,
                        )
                    ) or 0
            finally:
                current_tenant_var.reset(token)
        if due:
            logger.error("candidate retention: %d due within 30 days, ELIGO_SUPPRESSION_KEY not set", due)
            raise
        logger.warning("candidate retention: ELIGO_SUPPRESSION_KEY not set; nothing due within 30 days")
        return {"workspaces": len(tenants), "erased": 0, "key_missing": 1, "due_within_30_days": 0}
    total = {"workspaces": 0, "erased": 0}
    for tenant_id in tenants:
        token = current_tenant_var.set(str(tenant_id))
        try:
            async with SessionLocal() as session:
                total["erased"] += (await purge_expired(session, tenant_id=tenant_id))["erased"]
                await session.commit()
        finally:
            current_tenant_var.reset(token)
        total["workspaces"] += 1
    logger.info("candidate retention: %s", total)
    return total
