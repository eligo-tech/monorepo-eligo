"""ELI-79: a workspace's "Personalberatung" correction, and merged companies.

`companies.is_agency` — NULL follows Markt's name rule
(`hub_companies.staffing_name`); true/false is this workspace's correction
for the Markt sites linked to the company. On the tenant row, never on the
shared corpus: one workspace's correction must not change what another sees.

`companies.merged_identities` — the companies "Unternehmen zusammenführen"
merged into this one (id, name, town, source, external id), so a re-import,
"+ Unternehmen" and the erasure guard land on the kept company. Existing rows
get "[]" (json, as `JSONList` maps on Postgres).

Columns on an existing tenant table: its fail-closed RLS policy already
covers them. Nothing is backfilled: NULL and "[]" are the true state.

Classification: tenant record — a workspace's own decision and company
names; no personal data.

Revision ID: 0088
Revises: 0087
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0088"
down_revision: str | None = "0087"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> list[sa.Column]:
    """Fresh Column objects per call: one attached by `add_column` cannot be
    attached again in the same process."""
    return [
        sa.Column("is_agency", sa.Boolean(), nullable=True),
        sa.Column("merged_identities", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    ]


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("companies")}
    for column in _columns():
        if column.name not in have:
            op.add_column("companies", column)


def downgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("companies")}
    for column in _columns():
        if column.name in have:
            op.drop_column("companies", column.name)
