"""aiFind — ONE connector behind the ATS seam, not the ATS.

A customer's current system, nothing more: everything specific to it lives
in this file, and the rest of the product sees only `AtsConnector` and the
neutral records of `connectors/base.py`. Adding the next system is a module
beside this one plus a line in `factory.py`; removing this one when the
customer leaves it should not touch anything else.

Where the imported data lands is the design decision worth repeating.

Where this data lands is the whole design question, and it is not the hub.

`hub_*` is a SHARED corpus of public facts about the outside world: every
workspace reads the same Bundesagentur postings because they are the same for
everyone. These 37 jobs are the opposite — they are one workspace's client
mandates, naming its clients and the people it sells to. Putting them in the
shared corpus would publish one customer's book of business to every other
customer. So the import writes tenant-scoped `companies`, `managers` and `jobs`,
and nothing here touches a `hub_` table.

The module splits the way `hub/adapters` do and for the same reason: a pure
`parse_jobs` over a captured payload, and a thin client that does the network.
CI exercises the real parser with no network and no credentials.

Auth is the awkward part and worth recording. `aifind-ui` is a public SPA client
with direct access grants DISABLED — the correct posture for a browser client,
and it means a password grant returns `unauthorized_client`. The way in is the
flow a browser uses: authorization code + PKCE, driving the Keycloak login form.
That is why this needs an email and a password rather than an API key, and why
it is more code than an API client normally would be.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import re
import secrets
import urllib.parse
import dataclasses
import datetime as dt
from collections.abc import AsyncIterator
from functools import partial

import httpx

from app.domain.atsimport.connectors.base import (
    AtsExport,
    Credentials,
    FetchedDocument,
    SourcedCandidate,
    SourcedDocument,
    SourcedCompany,
    SourcedJob,
    SourcedManager,
    SourcedNote,
)

#: The vendor's own, identical for every customer.
KEYCLOAK_HOST = "kc.apps.aifind.de"
CLIENT_ID = "aifind-ui"

#: What each CUSTOMER of aiFind has of their own: a Keycloak realm and a
#: subdomain (`<customer>.apps.aifind.de`). These were module constants naming
#: one workspace — which meant the connector could only ever serve that one
#: workspace, and a second customer's credentials would have been sent to the
#: first customer's realm. They now come from `TenantSource.config`.
CONFIG_NEEDS = ("realm", "host")


def endpoints(config: dict[str, str] | None) -> tuple[str, str, str]:
    """`(issuer, redirect_uri, graphql_url)` for one workspace's instance.

    Raises rather than defaulting. A default here would be some customer's
    address, silently used by everyone who had not filled the form in — the
    exact bug this function exists to remove.
    """
    values = {k: str((config or {}).get(k) or "").strip() for k in CONFIG_NEEDS}
    missing = [k for k in CONFIG_NEEDS if not values[k]]
    if missing:
        raise ValueError(
            "aiFind braucht die Angabe der eigenen Instanz — es fehlt: "
            + ", ".join(missing)
            + ' (z. B. realm "muster", host "muster.apps.aifind.de")'
        )
    realm, host = values["realm"], values["host"]
    return (
        f"https://{KEYCLOAK_HOST}/auth/realms/{realm}",
        f"https://{host}/dashboard",
        f"https://{host}/api/graphql",
    )

#: Exactly the queries the app's own list screens issue, harvested from the
#: running client. Apollo introspection is DISABLED on their server, so a schema
#: cannot be read — these shapes can only be extended by observing the app, never
#: by guessing field names. Each is paired with the variables the app sends.
#:
#: What the source exposes per entity is thinner than its detail screens show:
#: the lists are lists. Anything richer (a candidate's CV, a job description)
#: needs the per-record query, which is a separate harvesting exercise.
QUERIES: dict[str, str] = {
    "companies": """
query companies($q: String, $size: Int!, $from: Int!, $sort: Sort) {
  companies(q: $q, size: $size, from: $from, sort: $sort) {
    total
    hits { id name added_by owner }
  }
}
""",
    "managers": """
query managers($q: String, $size: Int!, $from: Int!, $sort: Sort) {
  managers(q: $q, size: $size, from: $from, sort: $sort) {
    total
    hits { id first_name last_name job_title company { id name } added_by owner }
  }
}
""",
    "jobs": """
query jobs($q: String, $size: Int!, $from: Int!, $sort: Sort, $isOpen: Boolean, $onlySelf: Boolean) {
  jobs(q: $q, size: $size, from: $from, sort: $sort, isOpen: $isOpen, onlySelf: $onlySelf) {
    total
    hits {
      id title priority isOpen employment added_by owner
      manager { id first_name last_name }
      company { id name }
    }
  }
}
""",
    "candidates": """
query candidates($q: String, $size: Int!, $from: Int!, $sort: Sort) {
  candidates(q: $q, size: $size, from: $from, sort: $sort) {
    total
    hits { id first_name last_name job_title employment added_by owner address { zip } }
  }
}
""",
}

#: The per-candidate detail — the query the app's own candidate screen sends
#: (ELI-104, observed from the running client; introspection is off, so a
#: field name can only come from watching the app, never from a guess).
#:
#: An earlier note here said phone, languages, education, working experience,
#: motivation, notice period and salary were "absent from the Candidate
#: type". That was wrong: they are not flat fields, they live NESTED —
#: `telephones { … }` (a list, like on managers), `career { … }` (notice
#: period, salary, languages, relocation, motivation, availability),
#: `workingExperiences { … }` and `education_history { … }`. Probing for
#: flat names (`phone`, `languages`) found nothing because there is nothing
#: flat to find.
#:
#: `linkedIn_url` is camel-cased mid-word, as on managers. `attachments` are
#: the candidate's files; each `url` is downloaded with the same bearer token.
CANDIDATE_DETAIL_QUERY = """
query candidate($id: ID!) {
  candidate(id: $id) {
    id code first_name last_name sex date_of_birth namePrefix name_prefix
    job_title industry candidate_source current_company
    facebook_url linkedIn_url xing_url avatar_path
    address { street addition zip city country countryCode location }
    telephones { category number isPrimary }
    email additional_emails employment
    career {
      availability notice_period
      salary { currentAmount expectedAmount period currency }
      relocate travel_acceptance languages qualification experience
      motivation other_info placed placed_end totalYearsOfExperience
    }
    status { note }
    attachments { id name type url isOriginalCV isCV isSendout uploaded_by createdAt }
    added_by owner
    opt_in { enabled note changed_by changed_at gdprExpireDate }
    tags skills deleted deleted_by flowStatus
    workingExperiences { id jobTitle organization city countryCode startDate endDate description }
    education_history { id institute degree_name education_level city start_date end_date description }
    lastContactAt updatedAt
  }
}
"""


#: Per-manager detail. Probed field by field like the candidate one, and the
#: names matter: the server is snake_case for most fields but camelCase for
#: `lastContactAt`, and `telephones`/`addresses` are LISTS rather than the
#: singular `phone`/`address` the UI implies. Guessing any of that would have
#: produced an empty import that looked like missing data.
MANAGER_DETAIL_QUERY = """
query manager($id: ID!) {
  manager(id: $id) {
    id
    first_name
    last_name
    job_title
    department
    industry
    sex
    email
    code
    linkedIn_url
    xing_url
    facebook_url
    skills
    tags
    employment
    lastContactAt
    company { id name }
    telephones { number }
    addresses { street zip city country }
  }
}
"""

#: The conversation history. A ROOT query, not a field on Manager — which is why
#: every `manager { notes }` spelling came back absent. `refId` is the only
#: required key on NoteSearchInput. The same query serves CANDIDATES with the
#: candidate's id as `refId` (ELI-104): their "Candidate Qualification"
#: entries are the call summaries a recruiter calls transcripts.
CONTACT_NOTES_QUERY = """
query contactNotes($payload: NoteSearchInput!) {
  contactNotes(payload: $payload) {
    total
    notes { id note category createdAt owner { name username } }
  }
}
"""


#: The variables each list screen sends, minus paging. `onlySelf: False` matters:
#: the app defaults to the signed-in user's own records, and an import that
#: inherits that default silently misses every colleague's book.
DEFAULT_VARIABLES: dict[str, dict] = {
    "companies": {"sort": {"prop": "name", "dir": "ASC"}},
    "managers": {"sort": {"prop": "last_name", "dir": "ASC"}},
    "jobs": {
        "sort": {"prop": "createdAt", "dir": "DESC"},
        "isOpen": None,
        "onlySelf": False,
    },
    "candidates": {"sort": {"prop": "last_name", "dir": "ASC"}},
}

# `interviews` and `deals` are deliberately NOT imported yet. They exist in the
# source (1 and 5 records) and their queries were captured, but they describe
# process state — an interview belongs with `applications`, a deal with revenue
# reporting — and mapping process onto a model that does not yet have a home for
# it would invent semantics rather than import data.






def _name(first: object, last: object) -> str:
    """Join a padded name pair into one squeezed string.

    The source returns "Stefan " / "Graf". Concatenated naively that is
    "Stefan  Graf", and on the next import the same person arrives as a second
    manager whose only difference is a double space.
    """
    return " ".join(f"{first or ''} {last or ''}".split())


def _scalar(value: object) -> str | None:
    """One string from a field the source types inconsistently.

    `employment` comes back as a scalar on jobs ("Permanent") and as a LIST on
    candidates (["Contract", "Permanent"]) — a candidate can be open to several
    arrangements, a mandate is one. Assuming the scalar shape drove a DataError
    on the first real import, 391 candidates in.

    Joined rather than truncated to the first: "open to contract or permanent"
    is the fact, and dropping half of it silently narrows a candidate's
    availability.
    """
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value if str(v).strip()]
        return ", ".join(parts) or None
    return str(value).strip() or None


def _hits(payload: dict, operation: str) -> list[dict]:
    return ((payload.get("data") or {}).get(operation) or {}).get("hits") or []


def parse_companies(payload: dict) -> list[SourcedCompany]:
    out = []
    for hit in _hits(payload, "companies"):
        name = " ".join(str(hit.get("name") or "").split())
        if hit.get("id") and name:
            out.append(SourcedCompany(external_id=str(hit["id"]), name=name))
    return out


def parse_managers(payload: dict) -> list[SourcedManager]:
    out = []
    for hit in _hits(payload, "managers"):
        full = _name(hit.get("first_name"), hit.get("last_name"))
        if not hit.get("id") or not full or is_tombstone(full):
            # A person with no name is not a contact, and a tombstone is not a
            # person. Either would put a placeholder into the record.
            continue
        company = hit.get("company") or {}
        out.append(
            SourcedManager(
                external_id=str(hit["id"]),
                full_name=full,
                job_title=_scalar(hit.get("job_title")),
                company_external_id=(
                    str(company["id"]) if company.get("id") else None
                ),
            )
        )
    return out


def parse_candidates(payload: dict) -> list[SourcedCandidate]:
    out = []
    for hit in _hits(payload, "candidates"):
        full = _name(hit.get("first_name"), hit.get("last_name"))
        if not hit.get("id") or not full:
            continue
        address = hit.get("address") or {}
        out.append(
            SourcedCandidate(
                external_id=str(hit["id"]),
                full_name=full,
                job_title=_scalar(hit.get("job_title")),
                employment=_scalar(hit.get("employment")),
                postal_code=_scalar(address.get("zip")),
            )
        )
    return out


def parse_jobs(payload: dict) -> list[SourcedJob]:
    """GraphQL payload → normalized mandates. Pure: no network, no session."""
    jobs: list[SourcedJob] = []
    for hit in _hits(payload, "jobs"):
        if not hit.get("id") or not (hit.get("title") or "").strip():
            # An untitled mandate is not a mandate. Skipping beats importing a
            # row nobody can identify in a list.
            continue
        company = hit.get("company") or {}
        manager = hit.get("manager") or {}
        manager_name = _name(manager.get("first_name"), manager.get("last_name"))
        jobs.append(
            SourcedJob(
                external_id=str(hit["id"]),
                title=" ".join(str(hit["title"]).split()),
                is_open=bool(hit.get("isOpen")),
                priority=_scalar(hit.get("priority")),
                employment=_scalar(hit.get("employment")),
                company=(
                    SourcedCompany(
                        external_id=str(company["id"]),
                        name=" ".join(str(company.get("name") or "").split()),
                    )
                    if company.get("id") and company.get("name")
                    else None
                ),
                manager=(
                    SourcedManager(
                        external_id=str(manager["id"]),
                        full_name=manager_name,
                        company_external_id=(
                            str(company["id"]) if company.get("id") else None
                        ),
                    )
                    if manager.get("id") and manager_name
                    else None
                ),
                owner=(hit.get("owner") or hit.get("added_by") or None),
            )
        )
    return jobs



def _date_only(value: object) -> str | None:
    """1979-05-31T00:00:00.000Z -> 1979-05-31.

    `date_of_birth` is a String column here, so the timestamp would be stored
    verbatim — a birth date with a midnight UTC timestamp attached reads as
    precision the record does not have.
    """
    text = _scalar(value)
    return text.split("T")[0] if text else None


def parse_candidate_detail(
    payload: dict, notes: list | None = None, *, host: str | None = None
) -> SourcedCandidate | None:
    """One candidate's full record. Pure, like every other parser here.

    `host` is the workspace's own instance: an attachment whose URL points
    anywhere else is dropped, because the download sends the bearer token
    with it.
    """
    hit = (payload.get("data") or {}).get("candidate")
    if not hit or not hit.get("id"):
        return None
    full = _name(hit.get("first_name"), hit.get("last_name"))
    if not full:
        return None
    address = hit.get("address") or {}
    skills = hit.get("skills") or []
    career = hit.get("career") if isinstance(hit.get("career"), dict) else {}
    salary = career.get("salary") if isinstance(career.get("salary"), dict) else {}
    return SourcedCandidate(
        external_id=str(hit["id"]),
        full_name=full,
        job_title=_scalar(hit.get("job_title")),
        employment=_scalar(hit.get("employment")),
        postal_code=_scalar(address.get("zip")),
        first_name=_scalar(hit.get("first_name")),
        last_name=_scalar(hit.get("last_name")),
        sex=_scalar(hit.get("sex")),
        name_prefix=_scalar(hit.get("name_prefix")),
        date_of_birth=_date_only(hit.get("date_of_birth")),
        email=_scalar(hit.get("email")),
        xing_url=_scalar(hit.get("xing_url")),
        current_company=_scalar(hit.get("current_company")),
        industry=_scalar(hit.get("industry")),
        street=_scalar(address.get("street")),
        city=_scalar(address.get("city")),
        country=_scalar(address.get("country")),
        # Kept as a LIST: `Candidate.skills` is a JSON column and the matcher
        # reads individual skills. Flattening to a string here would make the
        # hard filter do string search over a sentence.
        skills=[str(x).strip() for x in skills if str(x).strip()],
        phone=_phone(hit.get("telephones")),
        linkedin_url=_scalar(hit.get("linkedIn_url")),
        languages=_languages(career.get("languages")),
        notice_period=_text(career.get("notice_period")),
        availability=_text(career.get("availability")),
        willing_to_relocate=_yes_no(career.get("relocate")),
        current_salary=_annual(salary, "currentAmount"),
        salary_expectation=_annual(salary, "expectedAmount"),
        total_years_experience=_text(career.get("totalYearsOfExperience")),
        motivation=_text(career.get("motivation")),
        work_history=_roles(hit.get("workingExperiences")),
        education=_education(hit.get("education_history")),
        notes=list(notes or []),
        documents=parse_attachments(hit.get("attachments"), host=host),
    )


# --- the richer candidate detail (ELI-104) ----------------------------------
#
# The fields inside `career` were observed as NAMES; not every value type was
# seen filled. Each reader below accepts the plausible shapes (string, number,
# list, object) and returns None for anything else: an unreadable value
# leaves the record's field empty rather than guessing.


def _author(owner: object) -> str | None:
    if isinstance(owner, str):
        return _scalar(owner)
    if not isinstance(owner, dict):
        return None
    return _scalar(owner.get("name")) or _scalar(owner.get("username"))


def _text(value: object) -> str | None:
    """A free-text field that may come as a string, a number or a list."""
    if isinstance(value, bool) or isinstance(value, dict):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        parts = [p for p in (_text(v) for v in value) if p]
        return ", ".join(parts) or None
    return _scalar(value)


def _phone(values: object) -> str | None:
    """The primary number, else the first one. The record has one column."""
    if not isinstance(values, (list, tuple)):
        return None
    numbers = [v for v in values if isinstance(v, dict) and _scalar(v.get("number"))]
    if not numbers:
        return None
    primary = next((v for v in numbers if v.get("isPrimary") is True), numbers[0])
    return _scalar(primary.get("number"))


def _languages(value: object) -> list[str]:
    """"Deutsch, Englisch" / ["Deutsch"] / [{"language": "Englisch", "level": "C1"}]."""
    if isinstance(value, str):
        return [p.strip() for p in re.split(r"[;,]", value) if p.strip()]
    out: list[str] = []
    for item in value if isinstance(value, (list, tuple)) else []:
        if isinstance(item, dict):
            name = _scalar(item.get("language") or item.get("name") or item.get("lang"))
            level = _scalar(item.get("level") or item.get("proficiency"))
            if name:
                out.append(f"{name} ({level})" if level else name)
        elif (text := _text(item)) is not None:
            out.append(text)
    return out


def _yes_no(value: object) -> str | None:
    """The record spells relocation "ja" / "nein"; anything unclear is None."""
    if isinstance(value, bool):
        return "ja" if value else "nein"
    text = (_text(value) or "").casefold()
    if text in {"ja", "yes", "true", "y"}:
        return "ja"
    if text in {"nein", "no", "false", "n"}:
        return "nein"
    return None


#: Periods that already mean "per year". A monthly or hourly figure is NOT
#: converted: ×12 or ×13 is a guess about a contract nobody here has seen,
#: and a wrong salary is worse than an empty one.
_ANNUAL = {"", "year", "yearly", "annual", "annually", "jahr", "jährlich", "p.a.", "pa"}


def _annual(salary: dict, key: str) -> int | None:
    amount = salary.get(key)
    if isinstance(amount, str):
        digits = re.sub(r"\D", "", re.split(r"[.,]\d{1,2}$", amount.strip())[0])
        amount = int(digits) if digits else None
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0:
        return None
    period = (_text(salary.get("period")) or "").casefold()
    currency = (_text(salary.get("currency")) or "EUR").upper()
    if period not in _ANNUAL or currency not in {"EUR", "€"}:
        return None
    return int(round(amount))


def _month_year(value: object) -> str:
    """2019-03-01T00:00:00.000Z -> 03/2019, the way a CV writes it."""
    text = _date_only(value) or ""
    match = re.match(r"^(\d{4})-(\d{2})", text)
    return f"{match.group(2)}/{match.group(1)}" if match else text


def _roles(values: object) -> list[dict]:
    out = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if not isinstance(v, dict):
            continue
        title = _scalar(v.get("jobTitle")) or ""
        company = _scalar(v.get("organization")) or ""
        if not (title or company):
            continue
        description = _scalar(v.get("description"))
        out.append({
            "title": title,
            "company": company,
            "location": _scalar(v.get("city")) or "",
            "start_date": _month_year(v.get("startDate")),
            "end_date": _month_year(v.get("endDate")),
            "highlights": [description] if description else [],
        })
    return out


def _education(values: object) -> list[dict]:
    out = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if not isinstance(v, dict):
            continue
        degree = _scalar(v.get("degree_name")) or _scalar(v.get("education_level")) or ""
        institution = _scalar(v.get("institute")) or ""
        if not (degree or institution):
            continue
        out.append({
            "degree": degree,
            "institution": institution,
            "location": _scalar(v.get("city")) or "",
            "start_date": _month_year(v.get("start_date")),
            "end_date": _month_year(v.get("end_date")),
        })
    return out


# --- attachments --------------------------------------------------------------
#
# HOW A FILE'S KIND IS DECIDED. aiFind's own `isCV` / `isOriginalCV` flags are
# unreliable — observed FALSE on a file literally named "CV_….pdf" — so the
# kind is read from the FILE NAME, first rule that fits:
#
#   1. Zeugnis words (Zeugnis, Arbeitszeugnis, Referenz, Reference) → zeugnis
#   2. certificate words (Zertifikat, Certificate, Bescheinigung, Diplom,
#      Urkunde) → zertifikat
#   3. CV words (CV, Vita, Lebenslauf, Resume/Résumé, Curriculum, Profil) → cv
#   4. a source flag (`isCV` / `isOriginalCV`) is believed when it says YES —
#      the observed failure is a false "no" → cv
#   5. otherwise → sonstiges
#
# then one rule over the candidate's files together (ELI-104, "the newest CV
# for each"): EXACTLY ONE CV per candidate — the newest file the rules above
# call a CV; when none is, the newest PDF/DOCX/DOC that is not a Zeugnis or
# Zertifikat. Older CVs are kept as `sonstiges`, so the labelled, read CV is
# always the current one (`_one_cv`).
#
# Only PDF, DOCX, DOC and TXT are fetched. Any other type (images, archives,
# spreadsheets) is not downloaded and is counted as skipped ("type").

#: Extension → the content type the file is stored with.
ALLOWED_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "doc": "application/msword",
    "txt": "text/plain",
}
_READABLE = {"pdf", "docx", "doc"}

_ZEUGNIS = re.compile(r"zeugnis|referenz|reference", re.IGNORECASE)
_ZERTIFIKAT = re.compile(r"zertifikat|certificate|bescheinigung|diplom|urkunde", re.IGNORECASE)
_CV = re.compile(
    r"(?:^|[^a-zäöüß])(?:cv|vita)(?:[^a-zäöüß]|$)|lebenslauf|curriculum|r[eé]sum[eé]|profil",
    re.IGNORECASE,
)


def extension(filename: str) -> str:
    name = filename.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].casefold() if "." in name else ""


def classify_attachment(filename: str, *, flagged_cv: bool = False) -> str:
    """One file's kind from its name (the rules above)."""
    if _ZEUGNIS.search(filename):
        return "zeugnis"
    if _ZERTIFIKAT.search(filename):
        return "zertifikat"
    if _CV.search(filename) or flagged_cv:
        return "cv"
    return "sonstiges"


def _on_host(url: str, host: str | None) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "https" and (host is None or parsed.netloc == host)


def parse_attachments(values: object, *, host: str | None = None) -> list[SourcedDocument]:
    """The candidate's files as neutral documents — every one, typed or not.

    A file of a type that is not fetched is KEPT (with `content_type` None),
    so the run counts it as skipped instead of losing it silently. A file on
    another host is dropped (see `parse_candidate_detail`).
    """
    docs: list[SourcedDocument] = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if not isinstance(v, dict) or not v.get("id"):
            continue
        name = _scalar(v.get("name")) or ""
        url = _scalar(v.get("url")) or ""
        if not name or not url or not _on_host(url, host):
            continue
        flagged = v.get("isCV") is True or v.get("isOriginalCV") is True
        docs.append(
            SourcedDocument(
                external_id=str(v["id"]),
                filename=name[:300],
                url=url,
                kind=classify_attachment(name, flagged_cv=flagged),
                content_type=ALLOWED_TYPES.get(extension(name)),
                created_at=_scalar(v.get("createdAt")),
            )
        )
    return _one_cv(docs)


def _when(value: str | None) -> float:
    """A sortable time from aiFind's `createdAt` (ISO string or epoch ms).
    Unknown → -inf, so a dated file always counts as newer."""
    if not value:
        return float("-inf")
    text = value.strip()
    if text.isdigit():
        n = float(text)
        return n / 1000 if n > 1e11 else n
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("-inf")


def _one_cv(docs: list[SourcedDocument]) -> list[SourcedDocument]:
    """ELI-104: exactly ONE CV per candidate — the newest.

    The newest file named like a CV is the CV; when no file is named like
    one, the newest readable document that is not a Zeugnis/Zertifikat is.
    Every other CV-ish file is kept, as `sonstiges`, so the CV that is
    labelled and read is always the current one. Equal or missing dates keep
    the source's order (first listed wins).
    """
    if not docs:
        return docs
    order = {id(d): i for i, d in enumerate(docs)}

    def newest(pool: list[SourcedDocument]) -> SourcedDocument | None:
        return max(pool, key=lambda d: (_when(d.created_at), -order[id(d)]), default=None)

    named = [d for d in docs if d.kind == "cv"]
    chosen = newest(named) or newest(
        [d for d in docs if d.kind == "sonstiges" and extension(d.filename) in _READABLE]
    )
    return [
        dataclasses.replace(d, kind="cv") if d is chosen
        else dataclasses.replace(d, kind="sonstiges") if d.kind == "cv"
        else d
        for d in docs
    ]



#: Names the source uses as a TOMBSTONE rather than as a person. aiFind keeps
#: the row when an account is removed and renames it, so the record still
#: carries a role and skills but no human and no way to reach one. Importing
#: them puts placeholders in a contact list where they read as real people —
#: five arrived in the first run, titled "Leitung HR Allianz", "Recruiter",
#: "HR Managerin".
#:
#: Matched exactly rather than by substring: a real person can be called
#: "Userkamp" and deleting them would be worse than keeping a tombstone.
TOMBSTONE_NAMES = frozenset({"deleted user", "geloeschter benutzer", "gelöschter benutzer"})


def is_tombstone(full_name: str) -> bool:
    return " ".join(full_name.split()).casefold() in TOMBSTONE_NAMES


def _first(values: object, key: str) -> str | None:
    """First entry of a list-of-objects field.

    `telephones` and `addresses` are lists because a person can have several.
    The profile screen shows one, and a CRM row has one column, so the first is
    taken — and the fact that the rest are dropped is stated here rather than
    discovered later by someone wondering where a second number went.
    """
    if not isinstance(values, (list, tuple)) or not values:
        return None
    first = values[0]
    return _scalar(first.get(key)) if isinstance(first, dict) else None


def parse_manager_detail(payload: dict, notes: list | None = None) -> SourcedManager | None:
    """One manager's full record, with their conversation history attached."""
    hit = (payload.get("data") or {}).get("manager")
    if not hit or not hit.get("id"):
        return None
    full = _name(hit.get("first_name"), hit.get("last_name"))
    if not full or is_tombstone(full):
        return None
    company = hit.get("company") or {}
    return SourcedManager(
        external_id=str(hit["id"]),
        full_name=full,
        job_title=_scalar(hit.get("job_title")),
        company_external_id=str(company["id"]) if company.get("id") else None,
        first_name=_scalar(hit.get("first_name")),
        last_name=_scalar(hit.get("last_name")),
        department=_scalar(hit.get("department")),
        industry=_scalar(hit.get("industry")),
        sex=_scalar(hit.get("sex")),
        email=_scalar(hit.get("email")),
        phone=_first(hit.get("telephones"), "number"),
        code=_scalar(hit.get("code")),
        # "Looks for: Contract" — a list in the source, one line in the UI.
        looks_for=_scalar(hit.get("employment")),
        street=_first(hit.get("addresses"), "street"),
        postal_code=_first(hit.get("addresses"), "zip"),
        city=_first(hit.get("addresses"), "city"),
        country=_first(hit.get("addresses"), "country"),
        last_contact_at=_scalar(hit.get("lastContactAt")),
        # `linkedIn_url` — capital I mid-word, in a schema that is otherwise
        # snake_case. Spelled `linkedin_url` it silently returns nothing, which
        # looks exactly like a contact with no profile.
        linkedin_url=_scalar(hit.get("linkedIn_url")),
        xing_url=_scalar(hit.get("xing_url")),
        facebook_url=_scalar(hit.get("facebook_url")),
        skills=[str(x).strip() for x in (hit.get("skills") or []) if str(x).strip()],
        tags=[str(x).strip() for x in (hit.get("tags") or []) if str(x).strip()],
        notes=list(notes or []),
    )


def parse_notes(payload: dict) -> list[SourcedNote]:
    """Contact history. An empty note is dropped — a dated blank is not a record."""
    node = (payload.get("data") or {}).get("contactNotes") or {}
    out = []
    for note in node.get("notes") or []:
        text = _scalar(note.get("note"))
        if not note.get("id") or not text:
            continue
        out.append(
            SourcedNote(
                external_id=str(note["id"]),
                category=_scalar(note.get("category")),
                text=text,
                created_at=_scalar(note.get("createdAt")),
                author=_author(note.get("owner")),
            )
        )
    return out


PARSERS = {
    "companies": parse_companies,
    "managers": parse_managers,
    "jobs": parse_jobs,
    "candidates": parse_candidates,
}


async def fetch_access_token(
    client: httpx.AsyncClient,
    *,
    username: str,
    password: str,
    issuer: str,
    redirect_uri: str,
) -> str:
    """Authorization code + PKCE against Keycloak, driving the login form.

    A password grant is refused — `aifind-ui` is a public client with direct
    access grants off — so this walks the same path a browser does.
    """
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode()
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    page = await client.get(
        f"{issuer}/protocol/openid-connect/auth",
        params={
            "client_id": CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": secrets.token_hex(8),
            "nonce": secrets.token_hex(8),
        },
    )
    page.raise_for_status()
    form = re.search(r'action="([^"]+)"', page.text)
    if not form:
        raise RuntimeError("Keycloak login form not found — the flow has changed")

    posted = await client.post(
        html.unescape(form.group(1)),
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    location = posted.headers.get("location", "")
    if "code=" not in location:
        # Never echo the response body: a failed Keycloak login renders the form
        # again, and the form contains the submitted username.
        raise RuntimeError(
            f"aiFind login did not return an authorization code "
            f"(HTTP {posted.status_code}) — check AI_FIND_EMAIL / AI_FIND_PWD"
        )
    code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["code"][0]

    token = await client.post(
        f"{issuer}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
    )
    token.raise_for_status()
    return token.json()["access_token"]


async def fetch_all(
    client: httpx.AsyncClient,
    *,
    token: str,
    operation: str,
    graphql_url: str,
    page_size: int = 200,
) -> list:
    """Every record of one entity, paged, parsed.

    Pages rather than asking for everything at once: `managers` is 650 rows and
    a source that answers a size=1000 request today may cap it tomorrow. The
    loop stops on `total`, not on an empty page, so a short page caused by a
    server-side cap does not look like the end of the data.
    """
    parser = PARSERS[operation]
    variables = {"q": "", **DEFAULT_VARIABLES[operation]}
    records: list = []
    total = None
    offset = 0
    while total is None or offset < total:
        response = await client.post(
            graphql_url,
            headers={"authorization": f"Bearer {token}"},
            json={
                "operationName": operation,
                "query": QUERIES[operation],
                "variables": {**variables, "from": offset, "size": page_size},
            },
        )
        response.raise_for_status()
        body = response.json()
        if body.get("errors"):
            raise RuntimeError(
                f"aiFind {operation}: {body['errors'][0].get('message')}"
            )
        node = (body.get("data") or {}).get(operation) or {}
        total = node.get("total", 0)
        page = parser(body)
        records.extend(page)
        got = len(node.get("hits") or [])
        if got == 0:
            break
        offset += got
    return records

async def fetch_candidate_details(
    client: httpx.AsyncClient,
    *,
    token: "str | _Auth",
    external_ids: list[str],
    graphql_url: str,
    concurrency: int = 4,
    on_progress=None,
    with_notes: bool = True,
) -> list[SourcedCandidate]:
    """One detail call per candidate (plus one for their notes), paced.

    The source has no bulk detail query — the list returns six fields and
    everything else needs `candidate(id:)`. That is 391 requests against someone
    else's production API, so it runs a few at a time rather than all at once:
    politeness toward a system we are a guest on, and a semaphore is the whole
    of the mechanism.

    A single failed record is skipped, not fatal. Losing one candidate's skills
    is a gap; losing the run because of one is an outage.
    """
    semaphore = asyncio.Semaphore(concurrency)
    results: list[SourcedCandidate] = []
    host = urllib.parse.urlparse(graphql_url).netloc

    async def one(external_id: str) -> None:
        async with semaphore:
            try:
                response = await _post(client, token, graphql_url, {
                    "operationName": "candidate",
                    "query": CANDIDATE_DETAIL_QUERY,
                    "variables": {"id": external_id},
                })
                response.raise_for_status()
                body = response.json()
                if body.get("errors"):
                    return
                notes: list[SourcedNote] = []
                if with_notes:
                    # ELI-104: the candidate's own history — the qualification
                    # call summaries live here, not on the candidate type.
                    try:
                        answer = await _post(client, token, graphql_url, {
                            "operationName": "contactNotes",
                            "query": CONTACT_NOTES_QUERY,
                            "variables": {"payload": {"refId": external_id}},
                        })
                        if answer.status_code == 200:
                            notes = parse_notes(answer.json())
                    except Exception:
                        # The person is worth importing even without the history.
                        notes = []
                record = parse_candidate_detail(body, notes, host=host)
                if record is not None:
                    results.append(record)
            except Exception:
                return
            finally:
                if on_progress is not None:
                    on_progress(len(results))

    await asyncio.gather(*(one(i) for i in external_ids))
    return results


class _Auth:
    """The bearer token for one run, renewed by logging in again on a 401.

    A full run is a few thousand calls over many minutes, and an access token
    is short-lived by design. Before this, one token served the whole run and
    an expiry part-way through turned every later detail call into a silent
    skip — the record kept its list fields and looked complete.
    """

    def __init__(self, client: httpx.AsyncClient, *, login) -> None:
        self._client = client
        self._login = login
        self._lock = asyncio.Lock()
        self.token: str | None = None
        self.generation = 0

    async def renew(self, seen: int | None = None) -> None:
        async with self._lock:
            # Several requests may see the same expiry; one login serves all.
            if seen is not None and seen != self.generation:
                return
            self.token = await self._login(self._client)
            self.generation += 1


async def _send(
    client: httpx.AsyncClient, token: "str | _Auth", method: str, url: str, **kwargs
) -> httpx.Response:
    """One request with the run's bearer token; one re-login on a 401."""
    if isinstance(token, str):
        return await client.request(
            method, url, headers={"authorization": f"Bearer {token}", **kwargs.pop("headers", {})}, **kwargs
        )
    extra = kwargs.pop("headers", {})
    seen = token.generation
    response = await client.request(
        method, url, headers={"authorization": f"Bearer {token.token}", **extra}, **kwargs
    )
    if response.status_code == 401:
        await token.renew(seen)
        response = await client.request(
            method, url, headers={"authorization": f"Bearer {token.token}", **extra}, **kwargs
        )
    return response


async def _post(client: httpx.AsyncClient, token: "str | _Auth", url: str, payload: dict) -> httpx.Response:
    return await _send(client, token, "POST", url, json=payload)


#: Per file. A CV is well under a megabyte; a 15 MB "CV" is a scan of a
#: whole application folder and would cost disk out of proportion.
MAX_FILE_BYTES = 15 * 1024 * 1024
#: Seconds between two downloads — a guest on someone else's production.
DOWNLOAD_PAUSE = 0.2

#: What the first bytes of each stored type must be. A login page or an
#: error document served with status 200 must not be stored as a CV.
_MAGIC = {
    "application/pdf": (b"%PDF",),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (b"PK\x03\x04",),
    "application/msword": (b"\xd0\xcf\x11\xe0",),
}


def check_content(document: SourcedDocument, content: bytes) -> str | None:
    """None when the bytes are what the name says, else the skip reason."""
    if not content:
        return "empty"
    if len(content) > MAX_FILE_BYTES:
        return "too_large"
    expected = document.content_type
    if expected == "text/plain":
        head = content[:2048].lower()
        if b"<html" in head or b"<!doctype" in head or b"\x00" in head:
            return "content_mismatch"
        return None
    if not any(content.startswith(m) for m in _MAGIC.get(expected or "", ())):
        return "content_mismatch"
    return None


async def download_documents(
    client: httpx.AsyncClient,
    token: "str | _Auth",
    documents: list[SourcedDocument],
    *,
    pause: float = DOWNLOAD_PAUSE,
) -> AsyncIterator[FetchedDocument]:
    """Each document in turn, streamed with a size cap, never in parallel.

    The download is the app's own: `GET <url>` with the GraphQL bearer token.
    Every failure is a counted reason on that one file, never the run's end.
    """
    for i, doc in enumerate(documents):
        if doc.content_type is None:
            yield FetchedDocument(document=doc, skipped="type")
            continue
        if i and pause:
            await asyncio.sleep(pause)
        try:
            content, reason = await _get_capped(client, token, doc.url)
        except httpx.HTTPError as exc:
            yield FetchedDocument(document=doc, skipped=f"error_{type(exc).__name__}")
            continue
        reason = reason or check_content(doc, content or b"")
        if reason:
            yield FetchedDocument(document=doc, skipped=reason)
            continue
        yield FetchedDocument(document=doc, content=content, content_type=doc.content_type)


async def _get_capped(
    client: httpx.AsyncClient, token: "str | _Auth", url: str
) -> tuple[bytes | None, str | None]:
    """Stream one file, giving up past `MAX_FILE_BYTES` without holding more."""
    for attempt in (0, 1):
        auth = token if isinstance(token, _Auth) else None
        seen = auth.generation if auth else None
        bearer = auth.token if auth else token
        expired = False
        async with client.stream(
            "GET", url, headers={"authorization": f"Bearer {bearer}", "accept": "*/*"}
        ) as response:
            if response.status_code == 401 and auth is not None and attempt == 0:
                expired = True
            elif response.status_code != 200:
                return None, f"http_{response.status_code}"
            else:
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_FILE_BYTES:
                    return None, "too_large"
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        return None, "too_large"
                    chunks.append(chunk)
                return b"".join(chunks), None
        if expired:
            await auth.renew(seen)
    return None, "http_401"

async def fetch_manager_details(
    client: httpx.AsyncClient,
    *,
    token: str,
    external_ids: list[str],
    graphql_url: str,
    concurrency: int = 4,
    with_notes: bool = True,
) -> list[SourcedManager]:
    """Detail plus conversation history, one manager at a time, paced.

    Two calls per manager when notes are wanted — 650 contacts is 1,300 requests
    against someone else's production API, so a semaphore keeps a handful in
    flight rather than all of them.

    A failed manager is skipped, not fatal: losing one person's history is a
    gap, losing the run because of one is an outage.
    """
    semaphore = asyncio.Semaphore(concurrency)
    results: list[SourcedManager] = []

    async def one(external_id: str) -> None:
        async with semaphore:
            try:
                detail = await _post(client, token, graphql_url, {
                    "operationName": "manager",
                    "query": MANAGER_DETAIL_QUERY,
                    "variables": {"id": external_id},
                })
                detail.raise_for_status()
                body = detail.json()
                if body.get("errors"):
                    return

                notes: list[SourcedNote] = []
                if with_notes:
                    try:
                        response = await _post(client, token, graphql_url, {
                            "operationName": "contactNotes",
                            "query": CONTACT_NOTES_QUERY,
                            "variables": {"payload": {"refId": external_id}},
                        })
                        if response.status_code == 200:
                            notes = parse_notes(response.json())
                    except Exception:
                        # The person is worth importing even without the history.
                        notes = []

                record = parse_manager_detail(body, notes)
                if record is not None:
                    results.append(record)
            except Exception:
                return

    await asyncio.gather(*(one(i) for i in external_ids))
    return results


class AiFindConnector:
    """The seam's implementation for aiFind.

    `fetch` is the only method the rest of the product calls. The two detail
    passes are what make an import worth running — the list calls carry no
    skills, no phone numbers and no notes — and also the slow part, so a
    caller can skip them.
    """

    key = "aifind"
    label = "aiFind (ATS)"
    hint = "Laufender Abgleich — Firmen, Ansprechpartner, Mandate, Kandidaten"
    mode = "pull"
    needs = ("username", "secret")
    config_needs = CONFIG_NEEDS

    async def fetch(
        self, credentials: Credentials, *, with_details: bool = True
    ) -> AtsExport:
        if not credentials.username or not credentials.secret:
            raise ValueError("aiFind benötigt E-Mail und Passwort")
        # Before the login, so a workspace that has not named its instance is
        # told that rather than being sent to somebody else's realm and shown
        # "Login abgelehnt".
        issuer, redirect_uri, graphql_url = endpoints(credentials.config)
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            auth = self._auth(client, credentials)
            await auth.renew()
            fetch_one = partial(fetch_all, client, token=auth.token, graphql_url=graphql_url)
            export = AtsExport(
                companies=await fetch_one(operation="companies"),
                managers=await fetch_one(operation="managers"),
                jobs=await fetch_one(operation="jobs"),
                candidates=await fetch_one(operation="candidates"),
            )
            if not with_details:
                return export

            # Keep the list record for anyone a detail call lost, so a partial
            # detail pass never shrinks the import.
            detailed = await fetch_manager_details(
                client, token=auth, graphql_url=graphql_url,
                external_ids=[m.external_id for m in export.managers],
            )
            by_manager = {m.external_id: m for m in export.managers}
            by_manager.update({m.external_id: m for m in detailed})
            export.managers = list(by_manager.values())

            detailed_candidates = await fetch_candidate_details(
                client, token=auth, graphql_url=graphql_url,
                external_ids=[c.external_id for c in export.candidates],
            )
            by_candidate = {c.external_id: c for c in export.candidates}
            by_candidate.update({c.external_id: c for c in detailed_candidates})
            export.candidates = list(by_candidate.values())
        return export

    @staticmethod
    def _auth(client: httpx.AsyncClient, credentials: Credentials) -> _Auth:
        issuer, redirect_uri, _ = endpoints(credentials.config)
        return _Auth(client, login=partial(
            fetch_access_token,
            username=credentials.username,
            password=credentials.secret,
            issuer=issuer,
            redirect_uri=redirect_uri,
        ))

    async def iter_documents(
        self, credentials: Credentials, documents: list[SourcedDocument]
    ) -> AsyncIterator[FetchedDocument]:
        """The files behind `SourcedCandidate.documents` (ELI-104).

        Its own login, because it runs after the import has been written —
        minutes after `fetch` — and a token from then is not one to rely on.
        Only URLs on the workspace's own instance are requested: the bearer
        token goes with every one.
        """
        if not credentials.username or not credentials.secret:
            raise ValueError("aiFind benötigt E-Mail und Passwort")
        _, _, graphql_url = endpoints(credentials.config)
        host = urllib.parse.urlparse(graphql_url).netloc
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            auth = self._auth(client, credentials)
            await auth.renew()
            own = [d for d in documents if _on_host(d.url, host)]
            for doc in documents:
                if doc not in own:
                    yield FetchedDocument(document=doc, skipped="foreign_host")
            async for fetched in download_documents(client, auth, own):
                yield fetched
