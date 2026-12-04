"""Operator endpoints must be machine-only. Enforced by behaviour, not by grep.

F1 shipped past a review whose checklist claimed to cover it, because the check
was a grep over the FRONTEND for `/hub/ingest`. The frontend was clean; the
backend dependency quietly fell back to the human path. A rule that is only
checked where it happens to be easy to check is not enforced.

So this file does two things a grep cannot:

  * derives the machine-only route set from the app itself, by introspecting
    which routes depend on `get_ingest_tenant`, and requires it to match an
    explicit declaration — so adding an operator endpoint without declaring it
    fails, and declaring one that was never wired up fails too;
  * asserts the BEHAVIOUR with the strongest user credential that exists — a
    valid session for a real organisation — rather than trusting the wiring.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

import datetime as dt

from app.core.config import settings
from app.domain.hub.adapters.base import FetchResult

# Every endpoint that only a scheduled job may call. Keep in step with the
# routers; the first test fails loudly if they drift apart.
DECLARED_OPERATOR_ROUTES: set[tuple[str, str]] = {
    ("POST", "/hub/ingest"),
    ("POST", "/hub/descriptions/fetch"),
    ("POST", "/hub/partner-pages/fetch"),
    ("POST", "/hub/maintenance/expire-stale"),
    # Liveness: the full listing and per-ad checks are outbound reads of the
    # source; active/mark read and write the corpus for the nightly job.
    ("POST", "/hub/liveness/listing"),
    ("GET", "/hub/liveness/active"),
    ("POST", "/hub/liveness/mark"),
    ("POST", "/hub/liveness/check"),
    # Employers' ATS boards: discovery writes slugs; sync reads their feeds.
    ("POST", "/hub/ats/boards"),
    ("POST", "/hub/ats/sync"),
    # Keys existing ads for vacancy dedupe — a bounded corpus write.
    ("POST", "/hub/vacancy-keys/backfill"),
    # Labels existing ads tech/other — a bounded corpus write.
    ("POST", "/hub/job-families/backfill"),
    # Stores the persons open ads name (hub_ad_contacts) — a bounded corpus write.
    ("POST", "/hub/ad-contacts/backfill"),
    ("POST", "/hub/ad-contacts/model-backfill"),
    # ELI-54: headcount from ad texts (a corpus write) and Wikidata (outbound).
    ("POST", "/hub/headcount/backfill"),
    ("POST", "/hub/headcount/wikidata"),
    ("GET", "/hub/crawl-profiles"),
    ("POST", "/hub/crawl-profiles/mark-crawled"),
    # Rebuilds the agency finder's derived profiles from the corpus.
    ("POST", "/hub/agencies/refresh"),
    # Fetches agency homepages + Impressum pages — an outbound crawl.
    ("POST", "/hub/agencies/sites/check"),
    ("POST", "/hub/employers/sites/check"),
    ("POST", "/hub/company-links/auto"),
    # ELI-39: fetches workspace companies' homepages + Impressum — outbound.
    ("POST", "/hub/companies/impressum/check"),
    # Read-only, but it sums every workspace's client list: never a user's.
    ("GET", "/hub/companies/impressum/totals"),
    ("POST", "/hub/corpus-snapshots/refresh"),
    # Not a crawl of a public source — a workspace's own ATS — but it
    # decrypts that workspace's password, so it is machine-only for the same
    # fail-closed reason.
    ("POST", "/tenant-sources/run-imports"),
    # Erases expired AI proposals in every workspace (GDPR Art. 5(1)(e)).
    ("POST", "/proposals/maintenance/expire"),
    # ELI-72: erases candidates archived more than 180 days ago, in every
    # workspace — the 6-month promise of "Kandidat löschen".
    ("POST", "/candidates/maintenance/purge-archived"),
    # ELI-104: reads imported CVs with the LLM in every workspace — manual,
    # machine-only (cv-parse.yml, workflow_dispatch).
    ("POST", "/candidates/maintenance/parse-imported-cvs"),
}

_TOKEN = "t" * 44


def _api_routes(router):
    """Walk nested routers — this FastAPI keeps included routers unflattened."""
    for route in getattr(router, "routes", []):
        if isinstance(route, APIRoute):
            yield route
        else:
            inner = getattr(route, "original_router", None)
            if inner is not None:
                yield from _api_routes(inner)


def _dependency_names(route: APIRoute) -> set[str]:
    return {
        dep.call.__name__
        for dep in route.dependant.dependencies
        if getattr(dep, "call", None) is not None
    }


def _machine_routes(app) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for route in _api_routes(app):
        if "get_ingest_tenant" in _dependency_names(route):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                found.add((method, route.path))
    return found


def test_the_declared_operator_set_matches_the_wiring() -> None:
    """A new machine endpoint cannot appear without being declared and tested."""
    from app.main import app

    assert _machine_routes(app) == DECLARED_OPERATOR_ROUTES


def test_no_operator_route_also_accepts_the_human_dependency() -> None:
    """`get_current_tenant` on an operator route would reopen F1 exactly."""
    from app.main import app

    for route in _api_routes(app):
        methods = route.methods - {"HEAD", "OPTIONS"}
        if any((m, route.path) in DECLARED_OPERATOR_ROUTES for m in methods):
            assert "get_current_tenant" not in _dependency_names(route), route.path


@pytest.mark.parametrize(("method", "path"), sorted(DECLARED_OPERATOR_ROUTES))
async def test_a_valid_user_session_is_refused(method, path, monkeypatch) -> None:
    """The strongest user credential that exists must still be refused."""
    from app.core import auth as auth_module
    from app.main import app

    monkeypatch.setattr(settings, "ingest_token", _TOKEN)
    monkeypatch.setattr(settings, "auth_enabled", True)
    # A real, valid session for a real organisation.
    monkeypatch.setattr(
        auth_module, "verify_token", lambda _t: {"org_id": "org_real", "sub": "user_1"}
    )

    url = f"{settings.api_v1_prefix}{path}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.request(
            method, url, json={}, headers={"Authorization": "Bearer real-user-session"}
        )
    assert resp.status_code == 401, f"{method} {path} accepted a user session"
    assert "machine credential" in resp.json()["detail"]


class _StubAdapter:
    """A source that answers from memory.

    `POST /hub/ingest` with an empty body is a VALID request, so this test used
    to run a real crawl against the Bundesagentur API — on every CI run, from
    GitHub's network. It failed intermittently with a read timeout (2026-10-01,
    run 36868354414) and spent minutes when it passed. The guard under test is
    authorization; the network was never part of it.
    """

    name = "bundesagentur"

    async def fetch(self, query):  # noqa: ANN001 — mirrors SourceAdapter
        return FetchResult(
            source=self.name,
            request_url="stub://ingest",
            fetched_at=dt.datetime.now(dt.UTC),
            http_status=200,
            robots_allowed=True,
            postings=[],
            total_available=0,
        )

    async def fetch_listing(self, *, segment, filters, page):  # noqa: ANN001
        from app.domain.hub.adapters.bundesagentur import ListingPage

        return ListingPage(external_ids=[], records=0, total_available=0, facets={})

    async def check_live(self, external_id):  # noqa: ANN001
        return "live"


@pytest.mark.parametrize(("method", "path"), sorted(DECLARED_OPERATOR_ROUTES))
async def test_the_machine_credential_is_accepted(method, path, monkeypatch) -> None:
    """The other half: the guard must not lock out the scheduler itself."""
    from app.core import auth as auth_module
    from app.domain.hub import router as hub_router
    from app.main import app

    # No test in this suite may touch the internet: the routes are exercised
    # for their guard, and a third party's uptime must not decide whether CI
    # is green.
    monkeypatch.setattr(hub_router, "get_source_adapter", lambda _source: _StubAdapter())

    monkeypatch.setattr(settings, "ingest_token", _TOKEN)
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(
        auth_module,
        "verify_token",
        lambda _t: (_ for _ in ()).throw(AssertionError("must not reach Clerk")),
    )

    url = f"{settings.api_v1_prefix}{path}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.request(
            method, url, json={}, headers={"Authorization": f"Bearer {_TOKEN}"}
        )
    # Anything but an auth failure means it got past the guard: 200/201 for the
    # reads, 422 for a POST whose empty body is invalid.
    assert resp.status_code not in (401, 403), f"{method} {path} rejected the scheduler"
