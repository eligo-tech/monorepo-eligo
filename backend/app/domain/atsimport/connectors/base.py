"""The ATS seam: a recruiter's own system → neutral records this product stores.

Mirrors `hub/adapters` and `documents/extraction`, and for the same reason:
callers depend on the PROTOCOL, never on a vendor. The first integration
happened to be aiFind, and for a while its name was spread through the
importer, the runner, the credential store and the settings screen — which
made "the ATS" and "aiFind" the same word in the codebase. They are not. One
is a seam this product keeps; the other is a system a customer happens to use
today and will leave tomorrow.

Every connector splits in two, like the hub's adapters:

  * ``fetch`` — does I/O and returns an ``AtsExport``.
  * the parsers — PURE functions from a captured payload to records.

That split is what lets CI exercise a real vendor's mapping against a stored
response with no credentials and no network.

The records below are deliberately the plain shape of a recruiting CRM —
company, contact, mandate, candidate — not any vendor's. A connector's job is
to express its own system in these terms; nothing downstream should ever be
able to tell which system a row came from except by reading its `source`.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator
from typing import Literal, Protocol, runtime_checkable


@dataclasses.dataclass(frozen=True)
class SourcedNote:
    """One dated entry from a contact history — the relationship itself."""

    external_id: str
    category: str | None
    text: str
    created_at: str | None
    #: Who wrote it in the source, as the source names them ("Anna Muster").
    #: A display name, never an account here: the person may not be a user.
    author: str | None = None


@dataclasses.dataclass(frozen=True)
class SourcedDocument:
    """A file the source holds for a candidate — metadata only, no bytes.

    The bytes are fetched afterwards by `DocumentSource.iter_documents`, one
    at a time, so a book of several hundred CVs never sits in memory at once
    and a run can stop at a byte budget between two files.

    `kind` is the connector's reading of what the file is (a `DocumentKind`
    value): the vendor's own flags may be unreliable, and saying what a file
    is in neutral terms is the connector's job, not the importer's.
    """

    external_id: str
    filename: str
    url: str
    kind: str
    #: Derived from the file name; the download re-checks the bytes.
    content_type: str | None = None
    created_at: str | None = None


@dataclasses.dataclass(frozen=True)
class SourcedCompany:
    """A client account as the source holds it."""

    external_id: str
    name: str


@dataclasses.dataclass(frozen=True)
class SourcedManager:
    """A contact person at a client.

    Everything after `company_external_id` is typically a DETAIL call: list
    screens rarely carry phone numbers, skills or notes, and the detail pass
    is both the slow half of an import and the half worth running.
    """

    external_id: str
    full_name: str
    job_title: str | None = None
    company_external_id: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    department: str | None = None
    industry: str | None = None
    sex: str | None = None
    email: str | None = None
    phone: str | None = None
    code: str | None = None
    looks_for: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str | None = None
    last_contact_at: str | None = None
    linkedin_url: str | None = None
    xing_url: str | None = None
    facebook_url: str | None = None
    skills: list[str] = dataclasses.field(default_factory=list)
    tags: list[str] = dataclasses.field(default_factory=list)
    notes: list[SourcedNote] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class SourcedCandidate:
    """A person in the recruiter's own pool.

    `skills` is the field that decides whether the import was worth running: a
    hard filter cannot filter on a job title.
    """

    external_id: str
    full_name: str
    job_title: str | None = None
    employment: str | None = None
    postal_code: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    sex: str | None = None
    name_prefix: str | None = None
    date_of_birth: str | None = None
    email: str | None = None
    xing_url: str | None = None
    current_company: str | None = None
    industry: str | None = None
    street: str | None = None
    city: str | None = None
    country: str | None = None
    skills: list[str] = dataclasses.field(default_factory=list)
    # --- the richer detail (ELI-104). Every field optional: a source that
    # does not have one leaves the record's value alone.
    phone: str | None = None
    linkedin_url: str | None = None
    languages: list[str] = dataclasses.field(default_factory=list)
    notice_period: str | None = None
    availability: str | None = None
    #: "ja" | "nein", the record's spelling.
    willing_to_relocate: str | None = None
    current_salary: int | None = None
    salary_expectation: int | None = None
    total_years_experience: str | None = None
    motivation: str | None = None
    #: Structured roles in the record's `work_history` shape
    #: (title, company, location, start_date, end_date, highlights).
    work_history: list[dict] = dataclasses.field(default_factory=list)
    #: Structured entries in the record's `education` shape
    #: (degree, institution, location, start_date, end_date).
    education: list[dict] = dataclasses.field(default_factory=list)
    notes: list[SourcedNote] = dataclasses.field(default_factory=list)
    documents: list[SourcedDocument] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class SourcedJob:
    """One mandate. Company and manager are optional BY TYPE.

    A mandate logged before the client contact is known is an ordinary state
    in a CRM, and an importer that assumes otherwise breaks on the first one.
    """

    external_id: str
    title: str
    is_open: bool
    priority: str | None = None
    employment: str | None = None
    company: SourcedCompany | None = None
    manager: SourcedManager | None = None
    owner: str | None = None


@dataclasses.dataclass
class AtsExport:
    """Everything one connector could read for one account."""

    companies: list[SourcedCompany] = dataclasses.field(default_factory=list)
    managers: list[SourcedManager] = dataclasses.field(default_factory=list)
    jobs: list[SourcedJob] = dataclasses.field(default_factory=list)
    candidates: list[SourcedCandidate] = dataclasses.field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "companies": len(self.companies),
            "managers": len(self.managers),
            "jobs": len(self.jobs),
            "candidates": len(self.candidates),
        }


@dataclasses.dataclass(frozen=True)
class Credentials:
    """What a workspace stored for one source.

    Two fields cover both shapes seen so far: a login (user + password) and a
    token (`secret` alone). A connector states which it needs through
    `needs`, so the settings form can ask for exactly that and no more.

    `config` is the third thing a source can need and the one that is not a
    secret: WHICH INSTANCE of the vendor this workspace is on. A multi-tenant
    ATS gives each customer its own realm and hostname, so the address is a
    property of the customer, not of the integration — and a connector that
    hardcodes one is one customer's address compiled into every workspace's
    product. Declared per connector through `config_needs`, stored and
    returned in the clear because a hostname is not a credential and the
    recruiter needs to see which instance is connected.
    """

    username: str | None = None
    secret: str | None = None
    config: dict[str, str] = dataclasses.field(default_factory=dict)


#: How a source is read, which decides who may start it.
#:
#: "pull"  — the product logs in and reads on a SCHEDULE. Machine-triggered
#:           ingestion (ARCHITECTURE.md RULE 1): no user may start it.
#: "file"  — a human uploads an export they already have. Not ingestion at
#:           all: the data arrives with the request, nothing is crawled, and
#:           the person doing it is the one who owns the file.
#:
#: The distinction is not cosmetic. It decides whether a credential can be
#: stored for the source, whether the scheduled runner may pick it up, and
#: which control the settings screen draws.
Mode = Literal["pull", "file"]


@runtime_checkable
class AtsSource(Protocol):
    """One system this product can take a book of business from."""

    #: Stable identifier, written to every imported row as `source`, so it
    #: must not change once a workspace has used it.
    key: str
    #: What a human sees in the settings screen.
    label: str
    #: One line saying what it is, shown under the label.
    hint: str
    mode: Mode


@runtime_checkable
class AtsConnector(AtsSource, Protocol):
    """A source the product READS on a schedule, with stored credentials."""

    #: Which credential fields the form must ask for: "username", "secret".
    needs: tuple[str, ...]

    #: A connector MAY also declare
    #:
    #:     config_needs: tuple[str, ...]
    #:
    #: — the non-secret instance settings the form must ask for, which become
    #: the keys of `Credentials.config`. It is deliberately NOT part of this
    #: protocol: most systems have one address for everybody, and requiring
    #: every connector to write `config_needs = ()` to say "nothing special"
    #: makes the common case pay for the rare one. The registry reads it with
    #: a default, so a connector that is silent asks for nothing.

    async def fetch(
        self, credentials: Credentials, *, with_details: bool = True
    ) -> AtsExport:
        """Read the account. `with_details=False` skips the slow per-row pass."""
        ...


@dataclasses.dataclass(frozen=True)
class FetchedDocument:
    """One answer of `DocumentSource.iter_documents`: the bytes, or why not."""

    document: SourcedDocument
    content: bytes | None = None
    content_type: str | None = None
    #: Set when `content` is None — a short reason code that is COUNTED in
    #: the import summary ("too_large", "type", "http_404", …), never a name.
    skipped: str | None = None


@runtime_checkable
class DocumentSource(Protocol):
    """A connector that can also hand over the files behind its records.

    Optional, like `config_needs`: a source without files simply does not
    implement it, and the runner checks with `isinstance`. The runner calls
    it only inside a run a workspace asked for — never on its own.
    """

    def iter_documents(
        self, credentials: Credentials, documents: list[SourcedDocument]
    ) -> AsyncIterator[FetchedDocument]:
        """Download each document in turn (paced). The caller may stop early."""
        ...
