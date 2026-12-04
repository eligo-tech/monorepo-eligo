"""ELI-111: `candidates.source_skills` — an import's own skill list, kept.

aiFind delivered a keyword list per person (median 57 entries, up to 455,
many generic words). `documents/cv_skills.py` replaces `skills` with the
skills the person's CV names, each grounded in the CV text, and keeps the
import's list here as raw data: not shown, not matched on. NULL = never
replaced, which is the true state of every existing row.

Column on an existing tenant table: its fail-closed RLS policy covers it.
Erasing the candidate deletes the row, and this with it.
Classification: tenant record — personal data of the same kind as `skills`.

Revision ID: 0092
Revises: 0091
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0092"
down_revision: str | None = "0091"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("candidates")}
    if "source_skills" not in have:
        op.add_column("candidates", sa.Column("source_skills", sa.JSON(), nullable=True))


def downgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("candidates")}
    if "source_skills" in have:
        op.drop_column("candidates", "source_skills")
