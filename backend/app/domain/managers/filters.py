"""ELI-67: the Manager list's exact filters — Kontakt, Bereich, Bundesland.

"Alle Manager ohne Notiz die letzten 6 Monate · aus dem Bereich IT · aus
Unternehmen in Bayern · mit / ohne jeglichen Kontakt." Each is a plain SQL
predicate, deterministic and explainable; nothing here asks a model. An AI
search line may later SET these filters — it will never replace them.

**Kontakt reads `managers.last_contact_at`** — the date the list shows as
"Letzter Kontakt". It moves on a call, meeting, message or briefing that
reached the person (`CONTACT_INTERACTION_KINDS`), never on "Nicht erreicht"
(ELI-80) or a note to self, and an import carries the source system's own
date. Counting every `manager_interactions` row instead would call a manager
with three unanswered calls "contacted" and contradict the date on the row.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import ColumnElement, String, and_, false, func, literal_column, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.common import bundesland
from app.domain.companies.models import Company
from app.domain.managers.models import Manager

CONTACT_CHOICES = ("none", "with")

#: Quick chips for "Bereich". Plain synonym lists, matched against role
#: title and department, nothing fuzzy. Each entry:
#:   "it"           a whole word — IT, IT-Leiter, Head of IT; not Mitarbeiter
#:   "verkauf*"     a word starting so — Verkaufsleiter
#:   "*informatik*" anywhere — Wirtschaftsinformatik
#: Hyphens, slashes, dots, commas, brackets, "&" and "+" separate words.
AREA_GROUPS: dict[str, tuple[str, ...]] = {
    "it": (
        "it", "edv", "ikt", "cio", "cto", "*informatik*", "software*",
        "information technology", "informationstechnologie*", "digitalisierung*",
    ),
    "hr": (
        "hr", "chro", "personal*", "human resources", "people*", "recruiting*",
        "talent*", "*personalwesen*",
    ),
    "vertrieb": (
        "*vertrieb*", "sales", "verkauf*", "key account*", "business development", "cso",
    ),
    "finanzen": (
        "finanz*", "finance", "cfo", "controlling", "controller*", "buchhaltung*",
        "accounting", "rechnungswesen*", "treasury",
    ),
    "einkauf": (
        "*einkauf*", "procurement", "purchasing", "beschaffung*", "buyer*", "supply chain",
    ),
}

_SEPARATORS = "-/.,()&+:;|"


def _words(column) -> ColumnElement[str]:
    """' ' + lower(column) + ' ', separators turned into spaces — so a whole
    word is LIKE '% it %' in SQLite and Postgres alike (no regex needed)."""
    text = func.lower(func.coalesce(column, ""))
    for ch in _SEPARATORS:
        text = func.replace(text, ch, " ")
    space = literal_column("' '", String())
    return space.concat(text).concat(space)


def _escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _pattern(entry: str) -> str:
    """A LIKE pattern over `_words(...)` for one synonym entry."""
    inner = _escape(entry.strip("*").lower())
    if entry.startswith("*") and entry.endswith("*"):
        return f"%{inner}%"
    if entry.endswith("*"):
        return f"% {inner}%"
    return f"% {inner} %"


def _matches(entries: tuple[str, ...] | list[str]) -> ColumnElement[bool]:
    fields = (_words(Manager.role_title), _words(Manager.department))
    return or_(*(f.like(_pattern(e), escape="\\") for e in entries for f in fields))


def area_predicate(area: str | None, area_group: str | None) -> list[ColumnElement[bool]]:
    """Free text: three letters or fewer is a whole word ("IT", "HR", "CFO"
    must not hit Mitarbeiter or CHRO), longer is a plain substring ("leiter"
    finds Personalleiterin). The chip: its synonym list."""
    out: list[ColumnElement[bool]] = []
    term = (area or "").strip()
    if term:
        # Separators inside the term are words apart, as in the field.
        for ch in _SEPARATORS:
            term = term.replace(ch, " ")
        term = " ".join(term.split())
        if term:
            out.append(_matches([term if len(term) <= 3 else f"*{term}*"]))
    if area_group:
        out.append(_matches(AREA_GROUPS[area_group]))
    return out


def contact_predicate(contacted: str | None, no_contact_since: dt.date | None) -> list[ColumnElement[bool]]:
    out: list[ColumnElement[bool]] = []
    if contacted == "none":
        out.append(Manager.last_contact_at.is_(None))
    elif contacted == "with":
        out.append(Manager.last_contact_at.is_not(None))
    if no_contact_since is not None:
        # Midnight UTC of that day: contact ON the day counts as contact.
        cutoff = dt.datetime.combine(no_contact_since, dt.time.min, tzinfo=dt.UTC)
        out.append(or_(Manager.last_contact_at.is_(None), Manager.last_contact_at < cutoff))
    return out


def _own_plz_blank() -> ColumnElement[bool]:
    return func.length(func.trim(func.coalesce(Manager.postal_code, ""))) == 0


async def _companies_with_plz(session: AsyncSession, tenant_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """This workspace's companies whose free-text `location` holds a PLZ,
    with the PLZ. Parsed in Python — a regex SQLite cannot run — over the
    workspace's own rows only."""
    rows = await session.execute(
        select(Company.id, Company.location).where(
            Company.tenant_id == tenant_id, Company.location.is_not(None)
        )
    )
    return {cid: plz for cid, loc in rows.all() if (plz := bundesland.first_plz(loc))}


async def land_predicate(session: AsyncSession, tenant_id: uuid.UUID, land: str) -> ColumnElement[bool]:
    """A German state: the manager's own PLZ (country unstated or German);
    with no PLZ of their own, their company's PLZ from its `location`.
    Austria / Switzerland: the manager's `country`. No PLZ → no match."""
    if land in bundesland.COUNTRIES:
        return bundesland.country_in(Manager.country, land)
    german = or_(bundesland.country_blank(Manager.country), bundesland.country_in(Manager.country, "DE"))
    company_ids = [
        cid for cid, plz in (await _companies_with_plz(session, tenant_id)).items()
        if bundesland.land_for_plz(plz) == land
    ]
    via_company = and_(_own_plz_blank(), Manager.company_id.in_(company_ids)) if company_ids else false()
    return and_(german, or_(bundesland.plz_in_land(Manager.postal_code, land), via_company))


async def land_unknown_predicate(session: AsyncSession, tenant_id: uuid.UUID) -> ColumnElement[bool]:
    """Nothing to place the manager by: no PLZ of their own, no country, and
    a company whose `location` holds no PLZ either."""
    with_plz = list(await _companies_with_plz(session, tenant_id))
    no_company_plz = Manager.company_id.not_in(with_plz) if with_plz else true()
    return and_(_own_plz_blank(), bundesland.country_blank(Manager.country), no_company_plz)


LAND_CHOICES = tuple(bundesland.LAENDER) + tuple(bundesland.COUNTRIES)
