#!/usr/bin/env python
"""Replace imported candidates' keyword lists with their CV's skills (ELI-111).

    python -m scripts.cv_skills_replace --workspace <name>            # list only
    python -m scripts.cv_skills_replace --workspace <name> --apply    # write

Without --apply nothing is written: it prints how many candidates would get
their CV's skills and how many are left alone, and why. The rule is
`app/domain/documents/cv_skills.py`. No LLM call. After --apply every
candidate of the workspace is read back through `CandidateRead` (ELI-107).
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from sqlalchemy import func, select

from app.core.database import SessionLocal, current_tenant_var
from app.domain.candidates.models import Candidate
from app.domain.candidates.schemas import CandidateRead
from app.domain.documents import cv_skills
from app.domain.tenants.models import Tenant


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--tenant", help="workspace uuid")
    target.add_argument("--workspace", help="workspace by name (case-insensitive, exact)")
    parser.add_argument("--apply", action="store_true", help="write (default: list only)")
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


async def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    tenant_id = await _tenant(args)
    current_tenant_var.set(str(tenant_id))
    async with SessionLocal() as s:
        report = await cv_skills.replace_import_skills(s, tenant_id=tenant_id, apply=args.apply)
    print(report.as_dict())
    if not args.apply:
        print("list only — nothing written (use --apply)")
        return 0
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Candidate).where(Candidate.tenant_id == tenant_id))).all()
        bad = 0
        for row in rows:
            try:
                CandidateRead.model_validate(row)
            except ValueError:
                bad += 1
    print(f"read back: {len(rows)} candidates, unreadable: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
