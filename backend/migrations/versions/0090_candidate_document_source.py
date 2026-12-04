"""ELI-104: where a stored candidate file came from, so an import never stores it twice.

`candidate_documents.external_source` / `external_id` — the source system's
key (`aifind`) and its own id for the file (an aiFind attachment id). The ATS
import stores a candidate's files from the source; a second run (after a
partial failure, or a new request) recognises the files it already holds by
this pair and does not download them again. NULL for every file a person
uploaded — that is the true state of every existing row.

`candidate_documents.extracted_at` — when the manual CV-parse batch
(`POST /candidates/maintenance/parse-imported-cvs`) read an imported CV.
NULL = not read yet, which is what the batch selects.

Columns on an existing tenant table: its fail-closed RLS policy already
covers them. Nothing is backfilled.

Classification: tenant record — an opaque id from the workspace's own ATS;
no personal data of its own (the file it labels is personal data, unchanged).

Revision ID: 0090
Revises: 0089
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0090"
down_revision: str | None = "0089"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> list[sa.Column]:
    return [
        sa.Column("external_source", sa.String(80), nullable=True),
        sa.Column("external_id", sa.String(80), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("candidate_documents")}
    for column in _columns():
        if column.name not in have:
            op.add_column("candidate_documents", column)


def downgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("candidate_documents")}
    for column in _columns():
        if column.name in have:
            op.drop_column("candidate_documents", column.name)
