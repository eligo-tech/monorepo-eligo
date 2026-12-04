#!/usr/bin/env python
"""Merge duplicate candidates of one workspace — operator command (ELI-104).

    python -m scripts.dedup_candidates --workspace <name>            # list only
    python -m scripts.dedup_candidates --workspace <name> --apply    # merge

Without --apply nothing is written: it prints every group (the kept record
first) and the names held twice that are NOT merged because no contact is
shared. The rule is `app/domain/candidates/merge.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from sqlalchemy import func, select

from app.core.database import SessionLocal, current_tenant_var
from app.domain.candidates import merge
from app.domain.candidates.models import Candidate
from app.domain.tenants.models import Tenant


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--tenant", help="workspace uuid")
    target.add_argument("--workspace", help="workspace by name (case-insensitive, exact)")
    parser.add_argument("--apply", action="store_true", help="merge (default: list only)")
    return parser


async def _tenant(args: argparse.Namespace) -> uuid.UUID:
    from app.core.database import AdminSessionLocal

    if args.tenant:
        return uuid.UUID(args.tenant)
    async with AdminSessionLocal() as s:
        rows = (
            await s.scalars(select(Tenant.id).where(func.lower(Tenant.name) == args.workspace.strip().lower()))
        ).all()
    if len(rows) != 1:
        raise SystemExit(f"Workspace „{args.workspace}“: {len(rows)} Treffer")
    return rows[0]


def _line(c: Candidate) -> str:
    return f"{c.full_name} · {c.email or '—'} · {c.phone or '—'} · {c.external_source or 'eligo'}"


async def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    tenant_id = await _tenant(args)
    current_tenant_var.set(str(tenant_id))
    async with SessionLocal() as s:
        groups = await merge.find_duplicates(s, tenant_id=tenant_id)
        unsure = await merge.same_name_only(s, tenant_id=tenant_id)
        ids = [i for g in groups for i in (g.keep, *g.remove)]
        rows = {c.id: c for c in (await s.scalars(select(Candidate).where(Candidate.id.in_(ids)))).all()}
    for g in groups:
        print(f"BEHALTEN  {_line(rows[g.keep])}")
        for dup in g.remove:
            print(f"  merge   {_line(rows[dup])}")
    print(f"\n{len(groups)} Gruppen, {sum(len(g.remove) for g in groups)} Dubletten")
    if unsure:
        print("Gleicher Name, kein gemeinsamer Kontakt — NICHT zusammengeführt: " + ", ".join(unsure))
    if not args.apply:
        print("list only — nothing written (use --apply)")
        return 0
    async with SessionLocal() as s:
        print(await merge.merge_all(s, tenant_id=tenant_id, actor="Dublettenbereinigung (ELI-104)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
