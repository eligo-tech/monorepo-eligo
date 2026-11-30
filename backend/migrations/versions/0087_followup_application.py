"""ELI-82: a Wiedervorlage the process made when a candidate was presented.

`follow_ups.application_id` — set on the one follow-up a process makes when
its `vorgestellt` step gets a done date ("Feedback Kunde zu <Kandidat>
einholen", origin "process", due two working days later), null on every
other. It is what makes re-ticking or re-dating move that row instead of
adding a second, and un-ticking find it again.

Nullable, no default: no table rewrite, no backfill (processes presented
before this change get no follow-up after the fact). `origin` is a plain
String(10) with no check constraint, so the new value "process" needs no
DDL. ON DELETE CASCADE: the text names the candidate, so the row goes with
the process — an erasure deletes the candidate's processes and lists the
row itself as well. A column on an existing tenant table: its fail-closed
RLS policy (0074) already covers it.

Classification: tenant personal data, as the rest of `follow_ups`.

Revision ID: 0087
Revises: 0086
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0087"
down_revision: str | None = "0086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "follow_ups"
_COLUMN = "application_id"
_INDEX = "ix_follow_ups_application_id"
_FK = "fk_follow_ups_application_id"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return  # create_all builds it with the column
    if _COLUMN not in {c["name"] for c in inspector.get_columns(_TABLE)}:
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.Uuid(), nullable=True))
        if op.get_bind().dialect.name == "postgresql":
            op.create_foreign_key(_FK, _TABLE, "applications", [_COLUMN], ["id"], ondelete="CASCADE")
    if _INDEX not in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(_TABLE)}:
        op.create_index(_INDEX, _TABLE, [_COLUMN])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    if _INDEX in {i["name"] for i in inspector.get_indexes(_TABLE)}:
        op.drop_index(_INDEX, table_name=_TABLE)
    if _COLUMN in {c["name"] for c in inspector.get_columns(_TABLE)}:
        if op.get_bind().dialect.name == "postgresql":
            op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_FK}")
        op.drop_column(_TABLE, _COLUMN)
