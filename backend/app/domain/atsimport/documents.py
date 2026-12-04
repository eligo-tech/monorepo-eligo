"""A candidate's files from the workspace's own ATS (ELI-104).

The second half of a requested import, run right after the records are
written: the candidates now exist under their source id, so each file can be
hung on the right person. Never on its own — the runner calls this only
inside a run a workspace asked for, and a finished run re-fetches nothing.

Three rules decide what is stored:

  * Only onto a candidate this workspace holds LIVE under that source id.
    An archived (deleted) or erased person has no live row, so their files
    are never fetched — the import guard already refused to re-create them.
  * Never twice. A file the workspace already holds from this source (same
    `external_source` + `external_id`) is not even downloaded, so a re-run
    after a partial failure continues where the last one stopped.
  * Within a byte budget and a time budget per run. Files are bytea in
    Postgres and the disk is finite; past the budget the run stops between
    two files and says how many are left. Asking for the import again
    continues.

Writes are committed per file: a run cut short keeps everything it stored.
Tenant data only — `candidate_documents` carries the workspace's `tenant_id`;
nothing here touches a `hub_` table.
"""

from __future__ import annotations

import dataclasses
import time
import uuid
from collections import Counter
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import unattributed
from app.core.logging import get_logger
from app.domain.atsimport.connectors.base import (
    AtsExport,
    Credentials,
    DocumentSource,
    SourcedDocument,
)
from app.domain.candidates.archive import live
from app.domain.candidates.models import Candidate
from app.domain.common.enums import DocumentKind
from app.domain.documents.models import CandidateDocument

logger = get_logger(__name__)

#: Default byte budget per run. The Panam estimate (PR ELI-104): ~410
#: candidates, typically one CV of 100–500 KB plus the odd Zeugnis — roughly
#: 150–300 MB in all, so one run normally finishes inside this.
DEFAULT_BUDGET_BYTES = 500 * 1024 * 1024
#: Default time for the file half of a run, so the operator request returns
#: well before an HTTP proxy would cut it. What is left continues next time.
DEFAULT_BUDGET_SECONDS = 10 * 60

_KINDS = {k.value for k in DocumentKind}


@dataclasses.dataclass
class DocumentSummary:
    documents_found: int = 0
    documents_stored: int = 0
    cvs_stored: int = 0
    documents_bytes: int = 0
    #: Already held from an earlier run — not downloaded again.
    documents_existing: int = 0
    #: On a person this workspace does not hold live (archived, erased, or
    #: never imported) — not downloaded.
    documents_without_candidate: int = 0
    #: Left for the next run because a budget ran out.
    documents_left: int = 0
    skipped: Counter = dataclasses.field(default_factory=Counter)
    stopped: str | None = None

    def as_dict(self) -> dict[str, int | str]:
        """Flat, numbers first — the settings screen prints the numbers."""
        out: dict[str, int | str] = {
            k: v for k, v in dataclasses.asdict(self).items()
            if k not in ("skipped", "stopped")
        }
        out["documents_skipped"] = sum(self.skipped.values())
        for reason, n in sorted(self.skipped.items()):
            out[f"documents_skipped_{reason}"] = n
        if self.stopped:
            out["documents_stopped"] = self.stopped
        return out


async def plan(
    session: AsyncSession, *, tenant_id: uuid.UUID, export: AtsExport, source: str
) -> tuple[list[tuple[uuid.UUID, SourcedDocument]], DocumentSummary]:
    """Which files to fetch, onto which candidate. Reads only; no bytes."""
    summary = DocumentSummary()
    wanted = [c for c in export.candidates if c.documents]
    summary.documents_found = sum(len(c.documents) for c in wanted)
    if not wanted:
        return [], summary

    rows = await session.execute(
        select(Candidate.external_id, Candidate.id).where(
            Candidate.tenant_id == tenant_id,
            Candidate.external_source == source,
            Candidate.external_id.is_not(None),
            live(),
        )
    )
    by_external = {ext: cid for ext, cid in rows.all()}
    held = set(
        (
            await session.scalars(
                select(CandidateDocument.external_id).where(
                    CandidateDocument.tenant_id == tenant_id,
                    CandidateDocument.external_source == source,
                    CandidateDocument.external_id.is_not(None),
                )
            )
        ).all()
    )
    todo: list[tuple[uuid.UUID, SourcedDocument]] = []
    for record in wanted:
        candidate_id = by_external.get(record.external_id)
        for doc in record.documents:
            if candidate_id is None:
                summary.documents_without_candidate += 1
            elif doc.external_id in held:
                summary.documents_existing += 1
            else:
                held.add(doc.external_id)  # the same file listed twice
                todo.append((candidate_id, doc))
    return todo, summary


async def import_documents(
    session_factory: Callable[[], AsyncSession],
    *,
    tenant_id: uuid.UUID,
    connector: DocumentSource,
    credentials: Credentials,
    export: AtsExport,
    source: str,
    budget_bytes: int = DEFAULT_BUDGET_BYTES,
    budget_seconds: float = DEFAULT_BUDGET_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> DocumentSummary:
    """Download and store the files `plan` selects, one at a time."""
    async with session_factory() as session:
        todo, summary = await plan(session, tenant_id=tenant_id, export=export, source=source)
    if not todo:
        return summary

    owner = {doc.external_id: candidate_id for candidate_id, doc in todo}
    started = clock()
    handled = 0
    async with session_factory() as session:
        stream = connector.iter_documents(credentials, [doc for _, doc in todo])
        try:
            async for fetched in stream:
                handled += 1
                if fetched.content is None:
                    summary.skipped[fetched.skipped or "unknown"] += 1
                else:
                    size = len(fetched.content)
                    if summary.documents_bytes + size > budget_bytes:
                        # This file is NOT stored: the budget is a ceiling.
                        handled -= 1
                        summary.stopped = "budget"
                        break
                    doc = fetched.document
                    kind = doc.kind if doc.kind in _KINDS else DocumentKind.SONSTIGES.value
                    with unattributed():
                        session.add(
                            CandidateDocument(
                                tenant_id=tenant_id,
                                candidate_id=owner[doc.external_id],
                                kind=kind,
                                filename=doc.filename[:300],
                                content_type=fetched.content_type or doc.content_type or "application/octet-stream",
                                byte_size=size,
                                content=fetched.content,
                                external_source=source,
                                external_id=doc.external_id,
                            )
                        )
                        # Per file: a run cut short keeps what it stored.
                        await session.commit()
                    summary.documents_stored += 1
                    summary.cvs_stored += int(kind == DocumentKind.CV.value)
                    summary.documents_bytes += size
                if clock() - started > budget_seconds and handled < len(todo):
                    summary.stopped = "time"
                    break
        finally:
            await stream.aclose()
    summary.documents_left = len(todo) - handled
    logger.info(
        "documents for %s: %s stored, %s left (%s)",
        tenant_id, summary.documents_stored, summary.documents_left, summary.stopped or "done",
    )
    return summary
