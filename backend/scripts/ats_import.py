#!/usr/bin/env python
"""Import a workspace's own ATS book into the system-of-record — one-off.

Machine-triggered, like every other ingestion here (ARCHITECTURE.md RULE 1):
no user, no UI, no request handler. Run it by hand; nothing in the
application calls it.

    python -m scripts.ats_import --workspace Panam \\
        --realm panam --host panam.apps.aifind.de [--read-cvs] [--dry-run]

ELI-104: this is the path for a FINAL migration out of a system the workspace
is leaving (aiFind). It writes the records, then the candidates' files (CVs,
Zeugnisse, …), and with `--read-cvs` reads every imported CV once. Nothing is
saved under Einstellungen and nothing is scheduled. Re-running it is safe:
records are matched on their source id, files already held are skipped, and a
CV already read is not read again.

Credentials come from ELIGO_ATS_USER / ELIGO_ATS_SECRET (the older
AI_FIND_EMAIL / AI_FIND_PWD still work). Which instance of the vendor to read
— aiFind's realm and host — comes from `--realm` / `--host`, else
ELIGO_ATS_REALM / ELIGO_ATS_HOST; the connector refuses to guess it.

For a workspace that onboards itself and keeps using its system, prefer the
product path: Einstellungen → Datenquellen, run by `scripts/tenant_imports`.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid

from sqlalchemy import func, select

from app.core.database import AdminSessionLocal, SessionLocal, current_tenant_var
from app.domain.atsimport import documents, factory
from app.domain.atsimport import service as importer
from app.domain.atsimport.connectors.base import Credentials, DocumentSource
from app.domain.tenants.models import Tenant


def _credentials(*, realm: str | None, host: str | None) -> Credentials:
    """Login from env (new names first), instance from the flags or env."""
    config = {
        "realm": realm or os.getenv("ELIGO_ATS_REALM") or "",
        "host": host or os.getenv("ELIGO_ATS_HOST") or "",
    }
    return Credentials(
        username=os.getenv("ELIGO_ATS_USER") or os.getenv("AI_FIND_EMAIL"),
        secret=os.getenv("ELIGO_ATS_SECRET") or os.getenv("AI_FIND_PWD"),
        config={k: v for k, v in config.items() if v},
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--tenant", help="destination workspace uuid")
    target.add_argument("--workspace", help="destination workspace by name (case-insensitive, exact)")
    parser.add_argument(
        "--source", default="aifind", choices=factory.available(), help="which system to read"
    )
    parser.add_argument("--realm", help="the vendor instance's realm (aiFind: e.g. panam)")
    parser.add_argument("--host", help="the vendor instance's host (aiFind: e.g. panam.apps.aifind.de)")
    parser.add_argument("--dry-run", action="store_true", help="fetch and report, write nothing")
    parser.add_argument(
        "--no-details", action="store_true",
        help="skip the per-row detail pass (and with it notes and files)",
    )
    parser.add_argument(
        "--no-files", action="store_true", help="write the records and notes, but no files"
    )
    parser.add_argument(
        "--max-mb", type=int, default=2000,
        help="stop downloading files after this many MB (default 2000); a re-run continues",
    )
    parser.add_argument(
        "--max-minutes", type=int, default=120,
        help="stop downloading files after this many minutes (default 120); a re-run continues",
    )
    parser.add_argument(
        "--read-cvs", action="store_true",
        help="afterwards, read every imported CV once with the LLM (fills empty fields only)",
    )
    return parser


async def _resolve_tenant(args: argparse.Namespace) -> uuid.UUID:
    if args.tenant:
        return uuid.UUID(args.tenant)
    async with AdminSessionLocal() as session:
        rows = (
            await session.execute(
                select(Tenant.id, Tenant.name).where(
                    func.lower(Tenant.name) == args.workspace.strip().lower()
                )
            )
        ).all()
        if len(rows) == 1:
            return rows[0][0]
        names = sorted(n for n in (await session.scalars(select(Tenant.name))).all() if n)
    found = "keinen" if not rows else f"{len(rows)}"
    raise SystemExit(
        f"Workspace „{args.workspace}“: {found} Treffer. Vorhanden: {', '.join(names)}"
    )


async def _read_cvs(tenant_id: uuid.UUID) -> dict:
    """Every imported, unread CV of this workspace, once — under its own RLS."""
    from app.domain.documents import cv_batch

    token = current_tenant_var.set(str(tenant_id))
    try:
        async with SessionLocal() as session:
            summary = await cv_batch.run(session, tenant_id=tenant_id, limit=100_000)
    finally:
        current_tenant_var.reset(token)
    return summary.as_dict()


def _print(title: str, values: dict) -> None:
    print(title)
    for key, value in values.items():
        print(f"  {key}: {value}")


async def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    connector = factory.get_connector(args.source)
    credentials = _credentials(realm=args.realm, host=args.host)
    missing = [
        field
        for field in connector.needs
        if not getattr(credentials, field if field != "password" else "secret", None)
    ]
    if missing:
        print(
            f"{connector.label} braucht {', '.join(missing)} — "
            "ELIGO_ATS_USER / ELIGO_ATS_SECRET (oder AI_FIND_EMAIL / AI_FIND_PWD) setzen",
            file=sys.stderr,
        )
        return 1

    tenant_id = await _resolve_tenant(args)
    print(f"Workspace: {tenant_id}")

    # One fetch implementation, shared with the scheduled per-workspace runner
    # (`domain/tenantsources/runner.py`).
    export = await connector.fetch(credentials, with_details=not args.no_details)
    _print("Gelesen:", export.counts())

    if args.dry_run:
        if not args.no_details and isinstance(connector, DocumentSource):
            current_tenant_var.set(str(tenant_id))
            async with AdminSessionLocal() as session:
                _todo, plan = await documents.plan(
                    session, tenant_id=tenant_id, export=export, source=connector.key
                )
            plan.documents_left = len(_todo)
            _print("Dateien (würden geladen):", plan.as_dict())
        print("dry run — nothing written")
        return 0

    current_tenant_var.set(str(tenant_id))
    async with AdminSessionLocal() as session:
        summary = await importer.import_export(
            session, tenant_id=tenant_id, export=export, source=connector.key
        )
    _print("Datensätze:", summary.as_dict())

    if not args.no_details and not args.no_files and isinstance(connector, DocumentSource):
        files = await documents.import_documents(
            AdminSessionLocal,
            tenant_id=tenant_id,
            connector=connector,
            credentials=credentials,
            export=export,
            source=connector.key,
            budget_bytes=args.max_mb * 1024 * 1024,
            budget_seconds=args.max_minutes * 60,
        )
        _print("Dateien:", files.as_dict())
        if files.documents_left:
            print(f"  → {files.documents_left} Dateien offen: denselben Befehl erneut ausführen.")

    if args.read_cvs:
        _print("CVs gelesen:", await _read_cvs(tenant_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
