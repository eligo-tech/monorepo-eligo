"""ELI-72: "Kandidat löschen" archives now; the record is erased within 6 months.

`candidates.archived_at` — when an admin deleted the candidate. NULL is a
live candidate. Every list, search, picker, match and process view leaves an
archived candidate out, and a direct read by id answers 404. Archiving again
keeps the first date, so the clock cannot restart.

`candidates.archived_by_user_id` / `archived_by_name` — who did it, the same
kind of value `receipts.actor_user_id`/`actor_name` hold.

The 6-month promise is code, not a policy: the daily operator job
(`POST /candidates/maintenance/purge-archived`, `.github/workflows/
candidate-retention.yml`) erases every candidate archived more than 180 days
ago through `erasure.erase_candidate`, with the suppression fingerprint. It
fails when `ELIGO_SUPPRESSION_KEY` is unset rather than skip.

Columns on an existing tenant table: its fail-closed RLS policy already
covers them. Nothing is backfilled: NULL is the true state of every row.

Classification: personal data (a column on `candidates`), deleted with the
row by the erasure.

Revision ID: 0089
Revises: 0088
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0089"
down_revision: str | None = "0088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> list[sa.Column]:
    return [
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_by_user_id", sa.String(80), nullable=True),
        sa.Column("archived_by_name", sa.String(160), nullable=True),
    ]


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("candidates")}
    for column in _columns():
        if column.name not in have:
            op.add_column("candidates", column)


def downgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("candidates")}
    for column in _columns():
        if column.name in have:
            op.drop_column("candidates", column.name)
