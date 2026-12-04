"""ELI-107: `candidates.merged_identities` back to import-id strings.

The first candidate dedup run (ELI-104, 2026-12-04) stored each merged
copy as an object (`{"id", "source", "external_id", "merged_at"}`). The
column holds "source:id" strings everywhere else: the API reads it as
`list[str]`, and the erasure turns it into suppression import ids. The
objects made `GET /candidates` answer 500 for the whole workspace.

This rewrites every object to "source:external_id" and drops the ones
without an import id (a copy created in Eligo; its receipt says where it
went). Strings are kept; order is kept; duplicates are dropped.

Data only, on an existing tenant table: no schema change, RLS unchanged.
Runs on the owner connection (migrations/env.py), so it sees every tenant.
Classification: tenant record — opaque ATS ids, no personal data.

Revision ID: 0091
Revises: 0090
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0091"
down_revision: str | None = "0090"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def as_import_ids(value) -> list[str]:
    out: list[str] = []
    for item in value or []:
        if isinstance(item, dict):
            item = f"{item['source']}:{item['external_id']}" if item.get("source") and item.get("external_id") else None
        if isinstance(item, str) and item and item not in out:
            out.append(item)
    return out


def upgrade() -> None:
    candidates = sa.table(
        "candidates",
        sa.column("id", sa.Uuid()),
        sa.column("merged_identities", sa.JSON()),
    )
    bind = op.get_bind()
    rows = bind.execute(sa.select(candidates.c.id, candidates.c.merged_identities)).all()
    for cid, value in rows:
        if any(not isinstance(item, str) for item in value or []):
            bind.execute(
                candidates.update()
                .where(candidates.c.id == cid)
                .values(merged_identities=as_import_ids(value))
            )


def downgrade() -> None:
    # The objects carried nothing the strings do not, except a timestamp the
    # receipts keep. Nothing to restore.
    pass
