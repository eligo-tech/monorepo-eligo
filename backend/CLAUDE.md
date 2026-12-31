# Eligo Labs backend — architecture & contributor guide

AI-native recruitment platform. This document is the contract: it tells you
where code goes and which invariants you may **never** break.

---

## 0. Design principles — and exactly where each is enforced

These are not aspirations; each maps to a concrete, checkable mechanism in the
codebase. If a change violates one of these, it is wrong by definition.

| Principle | How it is enforced here (not just claimed) |
|-----------|--------------------------------------------|
| **Separation of concerns** | The six layers below, and the per-domain file split (§3): `router` (HTTP only) → `service` (business logic, **no FastAPI imports**) → `models` (persistence) → `schemas` (wire contracts). A router never contains business logic; a service never touches `Request`/`Response`. |
| **Encapsulation** | Business logic lives *inside* a domain's `service.py`; other layers call it, never its internals. Persistence is reached only through services — routers and agents never build queries. The write path is sealed: agents **cannot** call `session.add`/`commit`; the *only* door to the record is `verification.verify_and_commit` (§2.1). |
| **Abstraction / dependency inversion** | Volatile details sit behind stable interfaces: the `CVExtractor` **protocol** + `factory.py` (OpenAI today, any provider tomorrow — callers depend on the interface, not OpenAI); the `AtsConnector` protocol + `atsimport/factory.py` (**no vendor may be named outside `atsimport/connectors/`** — the importer takes the source key as data, the settings screen reads the registry); `JSONDict`/`JSONBDict` **portable column types** (json/jsonb on Postgres, TEXT on SQLite — see `common/types.py` for which to use) so domain code never branches on the DB; the laufwise gate expresses checks as declarative predicates, not inline `if`s. Providers/DBs are injected via `settings`, not hard-wired. |
| **Single source of truth** | The field set is defined once in `CV_FIELDS` (labels, order, schema enum all derive from it); the model registry (`registry.py`) is the one place every table is listed; design tokens live once in the frontend's `tailwind.config.js`. Add a thing in one place, not three. |
| **Single responsibility** | One module = one job. Extraction (`documents/extraction`), grounding/verification (`gate.py`, `verification/`), matching hard-filters vs. LLM ranking (§2.2) are separate units with narrow I/O contracts, each independently testable. |
| **Fail-closed / least surprise** | Unverifiable or low-confidence output never enters the record silently — it routes to review (§2.4) or is dropped with a receipt. Tenant isolation defaults on (RLS). Missing LLM/provider degrades to the heuristic fallback rather than 500-ing. |

When adding code, state (in the PR or a comment) which layer and domain it belongs
to; if it doesn't fit one, the abstraction is wrong — fix the boundary, don't
smuggle logic across it.

---

## 1. The layered architecture

Six conceptual layers, top to bottom:

1. **API** (`app/api`) — HTTP surface, versioned under `/api/v1`. Thin: it
   validates input and calls services.
2. **Domain** (`app/domain/*`) — the business. Each domain is self-contained.
3. **Agents** (`app/agents`) — narrow AI workers. They *propose*, never write.
4. **Verification** (`app/domain/verification`) — the trust boundary. The ONLY
   path from a proposal to the system-of-record. Records receipts.
5. **System-of-record** (`app/core/database` + each domain's `models.py`) —
   Postgres in prod (SQLite in the scaffold).
6. **Core** (`app/core`) — config, database engine/session, logging.

The differentiator is layer 4 sitting *between* agents (3) and the record (5).

---

## 2. Non-negotiable invariants

These are enforced in code. Do not route around them.

### 2.1 Agents propose · verification commits · receipts are append-only
- Agents (`app/agents/*`) return an `AgentResult` carrying `ProposedChange`
  objects. **They must never call `session.add`/`commit` on domain models.**
- The only bridge to persistence is
  `app.domain.verification.service.verify_and_commit`, invoked via
  `Agent.commit`. It runs postconditions, checks confidence, writes an
  `EnrichmentRecord`, and appends `Receipt`s.
- `Receipt`s are **append-only and hash-chained per tenant**, enforced by the
  DATABASE and not by convention: triggers refuse UPDATE and DELETE for every
  connection including the owner (attached to the table in `models.py`, so both
  `create_all` and Alembic install them). Migration 0014 revokes DELETE from
  the runtime role; UPDATE was re-granted by 0024 because a foreign key needs
  it, so for UPDATE the trigger is the only guard.
- **One update is allowed, and only one: an erasure's blackout** (GDPR Art.
  17, migration 0050). Summary → `BLACKOUT_SUMMARY`, payload →
  `{"erased_by": <ERASE receipt id>}`, every other column unchanged, and only
  when an ERASE receipt in the same workspace lists that receipt (an ERASE
  receipt itself can never be blacked out). `verify_chain` accepts a
  blacked-out row only if its ERASE receipt names it with that exact hash AND
  an `erasure_requests` row (insert-only for the app role) points at that
  ERASE receipt — the app role can append receipts, so the receipt alone is
  no licence. Change the trigger in `models.py` AND in a new migration —
  `tests/test_receipt_blackout.py` fails when they differ.
- New receipts hold **references only** — field names and record ids, never a
  value, an address or free text that may quote one. The value lives on
  `enrichment_records`, which an erasure deletes.
- Position is explicit. `chain_index` is a per-tenant sequence and
  `UNIQUE (tenant_id, chain_index)` is what makes the chain single-headed:
  reading the head and inserting is not atomic, so concurrent appends would
  otherwise both claim the same predecessor and make a valid workload look like
  tampering. `append_receipt` takes a per-tenant **transaction advisory lock**
  at the append — not when the caller's transaction opens — so appends
  serialise at the tail of the work rather than racing and being rejected;
  it still retries on conflict inside a SAVEPOINT, so a lost race never rolls
  back the caller's other work. The optimistic loop alone was quadratic: one
  cockpit page load fans out eight `POST /matching/job` calls for one tenant,
  which cost 28 rejected inserts to place 8 receipts and came within one
  scheduling accident of exhausting the five-attempt budget.
- `verify_chain` checks hashes AND contiguity — a hash chain alone would not
  notice a removed row whose successor was re-pointed. **Truncation at the head
  is still invisible from inside**; that needs an externally anchored head.
- Rationale: EU AI Act traceability + GDPR Art. 22 (a human-contestable trail
  behind every automated action).

### 2.2 Deterministic hard filters vs. LLM soft ranking (matching)
- `matching/service.apply_hard_filters` is **plain Python, no LLM**: work
  permit, location radius, salary cap, required certifications, must-have
  skills. A candidate failing any is excluded with an explicit reason.
- `matching/service.rerank_and_explain` is **the LLM boundary** — the only
  place a model plugs in. It returns `(score, strength, reasons)` where each
  `MatchReason` has `title / strength / evidence`.
- The LLM may re-rank candidates that already passed the hard filters. It may
  **never** override a hard filter, and its output is a recommendation for a
  human, never an automated decision (GDPR Art. 22).

### 2.3 Multi-tenancy
- Every core table has a `tenant_id` (via `TenantMixin`). **Every query filters
  by `tenant_id`.** Services take `tenant_id` explicitly; never query
  cross-tenant.

### 2.3a Every workspace pays (the paywall, 2026-12-08)
- `core/auth.get_current_actor` refuses with **402** `{code: "payment_required"}`
  unless `tenant_subscriptions` holds the workspace's row with plan `internal`,
  or `paid` and `paid_until` ≥ today (Berlin). No row = unpaid. Everything
  built on it (`get_current_tenant`, `require_admin`, …) inherits it; MCP
  checks the same in `mcp/server._run`. Auth disabled = not gated.
- Open to an unpaid workspace, via `get_current_actor_unpaid` only:
  `GET /billing/subscription` and the erasure routes (`require_admin_to_erase`
  — GDPR Art. 17 is owed regardless of payment). `tests/test_paywall.py`
  declares that set and attacks every other user route as an unpaid
  workspace. Machine routes (`ELIGO_INGEST_TOKEN`) are not gated.
- The app role may only SELECT the table (migration 0093, `apply_rls`);
  `scripts/set_subscription.py` (owner connection) unlocks and locks. Never a
  Railway env var.

### 2.4 Human-in-the-loop gates
- Low-confidence extraction → human review queue (not auto-committed).
- Enrichment from a third-party/public source → GDPR Art. 14 notification is
  flagged on the result.
- Outreach/presentations → **nothing is sent without explicit human approval**;
  the outreach agent only ever produces drafts.

### 2.5 LLM proposes, checks decide (CV extraction)
- **Extraction is vendor-neutral.** `domain/documents/extraction/` is a factory
  over a `CVExtractor` protocol (`text → ExtractedField[]`). `settings.llm_provider`
  selects the impl (`openai` today); **any provider falls back to the heuristic
  parser** when unavailable, so the feature runs offline and in CI. Add a provider
  = new module + one line in `factory.py`.
- **The LLM never decides — it proposes.** Every extracted value is gated by the
  confidence threshold *and* the **laufwise** pre/postcondition gate
  (`domain/documents/gate.py`), whose checks are **pure predicates over real
  state** (the [laufwise](https://github.com/dfadeeff/laufwise) invariant), never
  over model text: precondition (document has text) → extract → postcondition
  (e-mail syntactically valid; ≥1 field accepted) → persist → **re-query the DB
  and prove the row landed** (`candidate.exists == true`). A blocking precondition
  raises `PreconditionFailed` → HTTP 422; failed postconditions route to review.
  The gate's verdicts are surfaced in the result `notes` as the verification trace.

### 2.6 The hub is a SHARED corpus, not the system-of-record
- `domain/hub/` implements layers 1–2 (sources & ingestion). It holds observed
  evidence about the OUTSIDE world: `hub_companies`, `hub_job_postings`, and
  `hub_observations` (one append-only row per fetch — every posting links to the
  retrieval that produced it).
- **These three tables carry NO `tenant_id` — a deliberate, documented exception
  to §2.3.** "bayoonet AG is at 10115 Berlin and has three open roles" is a public
  fact, identical for every tenant; storing it per tenant would mean N copies of
  one truth and N crawls of one source. They are *reference data*, like a skills
  taxonomy — not the system-of-record, which stays strictly tenant-scoped. On
  Postgres they carry an explicitly permissive `shared_corpus_read` policy rather
  than RLS-off, so the intent is stated rather than looking forgotten.
- **The tenant boundary is `hub_company_link`** — which corpus companies a tenant
  watches, and which of their own `companies` rows each maps to. It carries
  `tenant_id` and gets the standard fail-closed policy. If you need to store
  something per tenant about a corpus company, it goes here; never add a
  `tenant_id` back onto the shared tables.

      hub_companies / hub_job_postings / hub_observations   shared public facts
                              ↓
      hub_company_link (tenant_id)        ← this tenant's interest
      companies → jobs (tenant_id)        ← this tenant's business

- **Ingestion does not go through `verify_and_commit`, and that is deliberate.**
  A posting landing in the corpus asserts nothing about any tenant's record, so it
  owes no receipt. The receipt is owed at the *crossing* — adopting a corpus
  company into `companies`, i.e. setting `HubCompanyLink.company_id` — and that
  goes through the gate like everything else. Do not "fix" this by routing crawls
  through verification; that would put a million market observations into the
  audit ledger. Merely *tracking* a company also leaves no receipt: noting
  interest asserts nothing about the record.
- What ingestion DOES owe is `hub/gate.py`, same discipline as `documents/gate.py`:
  precondition on the fetch (robots/ToS allows, HTTP 200) → parse → postcondition
  per record (attributable, deduplicable, resolvable identity) → persist →
  re-query the DB and prove the rows landed. Rejected records are counted and
  named in the ingest summary — a silent drop is a bug.
- **Identity is deterministic** (`hub/resolution.py`), same rule as the matcher:
  VAT → register court+number → registrable domain → normalized name + PLZ/city.
  `resolution_basis` records which rung matched, so a weak identity is visible.
  Fuzzy/LLM similarity belongs in a human review queue, never in an auto-merge.
- **Vacancy identity is deterministic too** (`hub/vacancy.py`): employer
  `normalized_name` + title without gender tags + postcode (else city). One
  role relayed by several boards or seen on several sources counts ONCE in
  every count and search list; an ad not yet keyed counts as itself.
- **`HubJobPosting` is NOT `jobs.Job`.** A `Job` is a client mandate driving
  `matching.apply_hard_filters` and the pipeline; a hub posting is a market
  signal. Promotion of a posting into a mandate is an explicit human action, so
  market noise can never reach the matcher.
- Sources sit behind the `SourceAdapter` protocol + `adapters/factory.py`, the
  same shape as `CVExtractor`. Each adapter splits into a pure `parse_response`
  and a thin HTTP wrapper, so CI exercises the real parser against a captured
  payload with no network. Adding a source = new module + one line in the factory.
- **Non-interactive callers** use `auth.get_ingest_tenant`: cron has no Clerk
  user, so `/hub/ingest` accepts a service token (`ELIGO_INGEST_TOKEN`) or a
  session JWT. Fail-closed — unset, only the Clerk path authenticates.

### 2.7 Ingestion is machine-triggered only.
- **No human-authenticated request may cause an outbound crawl.** Not from the
  UI, not from a logged-in user calling the API. Operator endpoints *do* exist
  and *are* request handlers — the scheduler calls `POST /hub/ingest` over HTTP —
  but they accept `ELIGO_INGEST_TOKEN` only, with no fallback to the Clerk path.
  Saying "no request handler may crawl" was false and let a critical hole ship.
- Enforced by `tests/test_operator_endpoints.py`, which derives the machine-only
  route set from the app and attacks each route with a valid user session. Add an
  operator endpoint → declare it there, or the test fails.
- Reasons, in order of weight: (1) a presentation control performing an outbound
  crawl collapses four layers into one; (2) N users × one button = N calls to a
  free public API for data already held; (3) GDPR Art. 30 / SOC 2 CC7 require
  collection to be a *described, scheduled, logged* activity, not a side effect
  of someone clicking; (4) "which user triggered this crawl?" has no good answer,
  while "the nightly job ran at 03:00" is auditable.
- The daily job is **Germany-wide, sharded by Bundesland — and that sharding is
  only ~83% complete.** Sharding is forced (the API caps any query at 10,000
  results, HTTP 400 past page 100, against ~709,700 open postings), but `wo=` is
  a place-NAME lookup, not a region selector: `wo=Hessen` returns 82 postings for
  an entire state because a village shares the name (same for Brandenburg and
  Sachsen; no spelling variant fixes it, and the `arbeitsort_plz` facet is
  truncated to 200 entries so it cannot supply a plan either). The exhaustive key
  is the ~8,200 five-digit PLZ — every posting has exactly one — and that is the
  fix, not yet built. **The job probes the nationwide total and prints the
  coverage it achieved every run**, so the gap stays visible instead of becoming
  an assumption. Never scope the crawl to one city; that was a placeholder.
- It crawls a **delta** (`published_since_days=1`), so a run upserts what changed
  instead of re-processing the corpus. That parameter is an **enum** — only
  `{0, 1, 7, 14, 28}` are honoured and the source silently returns ALL ~709,700
  postings for any other value, so `IngestRequest` constrains its type.
- Page on the source's `total_available`, never on the count of parsed records:
  a page holding one unattributable record comes back short and would silently
  truncate the shard.
- `deactivate_stale_postings` must **not** run off a publication-date delta. A
  posting published two months ago and still open is never re-listed, so its
  `last_seen_at` goes stale while the vacancy is live; sweeping on that basis
  closes real roles. Closing is `hub/liveness.py`'s job: a weekly full listing
  marks SUSPECTS (`unlisted_at`; it reaches ~82% of the source), and only the
  source's own not-found on the ad's detail page (404 + `STELLENANGEBOT_NICHT_
  GEFUNDEN`), after a known-live control answered 200, closes one (`closed_at`,
  with a `hub_observations` row) and deletes its payload.
- **Austria and Switzerland come from EURES** (`adapters/eures.py`,
  `scripts/hub_eures.py`, nightly after the BA ingest). 18 region buckets cover
  both countries completely (Oberösterreich split by NACE section). The source
  has no staffing filter, so the adapter sorts each ad (`staffing_signal`:
  brand → name → singular client phrase) and sets `SourcedPosting.segment`;
  the ingest honours a record's own segment over the query's. Ads that do not
  name their employer ("siehe Beschreibung") and BA ads EURES relays are
  dropped and counted in `IngestSummary.dropped`. No town or postcode exists,
  so identity uses `SourcedCompany.area` (`region:<country>:<region>`) and the
  vacancy key is the ad itself. Liveness runs per source (`?source=eures`):
  gone = 404 + `se.jv.error.notAvailable`.
- **Employers' own Personio boards** (`adapters/personio.py`, `hub/ats.py`,
  `scripts/hub_ats.py`, daily at 12:37 UTC — `.github/workflows/hub-ats.yml`).
  Boards are discovered from Common Crawl's and the Wayback Machine's URL
  indexes (`hub_ats_boards`), never
  by a user. The feed is a full snapshot: a DACH job it stops listing is closed
  (one empty or unreadable answer closes nothing; 404/410 retires the board).
  Office postcodes come from ONE job page per office (the page's
  `office_addresses` app data, schema.org as a fallback), cached on the board —
  so the same job on BA has the same company and vacancy key. Ingest goes
  through `service.merge_fetch`, the shared post-fetch path.
- **Employers' own Ashby boards** (`adapters/ashby.py`, same `hub/ats.py`
  sync, `--ats ashby`; the workflow runs one parallel job per board system).
  Ashby's public posting API is a full snapshot with each job's own address,
  so no job page is read; the company name comes from the board page title,
  once per board. Only DACH jobs are kept: the primary location, or a
  secondary one naming a DACH town — DACH as one country in a remote list is
  not a DACH job. Boards with no DACH job are re-read monthly. Each board
  system is a module with the same pure pieces (`valid_slug`, `feed_url`,
  `external_id`, `parse_feed`, `to_result`) registered in `ats.SOURCES`.
- **Greenhouse and Lever boards** (`adapters/greenhouse.py`, `adapters/lever.py`,
  same sync). Their locations are free text, read by `adapters/places.py`
  with three deterministic rules (a DACH country/region segment; a known DACH
  city as the only or last segment; otherwise not DACH — "Hamburg, NY" and
  "Basel, Germany" are refused, never guessed). Lever's EU instance is its
  own board system (`lever-eu`): its boards exist only on `*.eu.lever.co`, so
  its jobs' references carry `eu:` and the link opens the right host. New
  boards are synced in the order discovery found them; Greenhouse's EU host
  is discovered first.
- **Job family** (`hub/families.py`, `hub_job_postings.job_family`): `tech` or
  `other`, by deterministic rules on the title and the Bundesagentur's four IT
  `berufsfeld`s — tech = software, data, ML/AI, IT operations and security,
  product and design of digital products; not mechanical/electrical/automation/
  sales engineers. A non-tech ROLE (sales, recruiting, buying, law, CNC) always
  wins; a domain word ("Data Engineer Marketing") never excludes; product/
  design/research roles count on Ashby/Greenhouse/Lever boards or with a
  digital qualifier. Labelled at ingest; older ads by the nightly backfill
  (`--job-families`). `job_family_rules` records the rules version: bump
  `models.JOB_FAMILY_RULES` (plus a migration rebuilding the queue index) and
  the backfill re-labels every open ad. The Markt "Tech" filter reads it.
  Measured 2026-11-09: 33,573 of 702,630 open ads; 120 hand-labelled real
  titles (`tests/fixtures/families/`) guard precision and recall.
- **Markt's agency and size filters** (ELI-27). `hub_companies.staffing_name`
  is set at ingest by `resolution.looks_like_staffing_firm` — the EURES name
  rule (brands + staffing words), without its ad-text arm — and backfilled by
  migration 0070; "Personalberatungen ausblenden" (`exclude_agencies`) is a
  column check on it, never a name scan per request. ELI-79: a workspace
  corrects it on the company page (`PUT /companies/{id}/agency`,
  `companies/agency.py`) — `companies.is_agency` (NULL = follow Markt,
  migration 0088), never written to `hub_companies`; it applies to the Markt
  sites linked to that company, and `exclude_agencies` (with the request's
  `tenant_id`) and the "+ Lead" prefill's `is_agency` honour it. Size (`size=s|m|l|xl`)
  is the employer's open ads in the corpus over ALL its sites (1–4 · 5–19 ·
  20–99 · 100+) — the UI says "Offene Stellen", never "Mitarbeiter".
- **Employer headcount** (ELI-54, `hub/headcount.py`, migration 0082):
  `hub_companies.employees_min/max` (max NULL = open-ended) with provenance
  (`employees_source` ad_text · wikidata · eures, `_source_ref` = `<source>:
  <ad id>` or QID, `_evidence` = the quoted sentence, `_as_of`, `_rules`).
  Free sources only, no paid/licensed data. Filled by the weekly chain's
  `headcount` job (`scripts/hub_headcount.py`, after liveness, before the
  snapshot) through two operator routes: `POST /hub/headcount/backfill`
  reads the newest 20 ad texts of employers with new text (deterministic
  rules — team/department/site, leadership span, people served, hiring
  counts, parent-group totals are skipped; a worldwide total only when
  nothing else is said; most frequent value, tie → newest) and
  `POST /hub/headcount/wikidata` asks P1128 matched ONLY by official website
  (P856) = the stored registrable domain, batched SPARQL, paced, a 429 ends
  the pass, each request a `hub_observations` row. EURES
  `organisationSizeCode` is stored at ingest when it spells a band (empty in
  600/600 sampled ads). Which wins (`headcount.replaces`): the same source
  refreshes itself; otherwise the newest dated claim (an undated one is
  oldest). Markt's "Mitarbeitende" filter (`employees=1-3…10001+`, a range
  matches every bucket it overlaps, unknown size hidden and counted in
  `unknown_size`) is offered only while the snapshot's
  `facets.headcount.filter_available` (≥ 30 % of hiring employers sized);
  below it Markt shows the coverage instead. Bump `HEADCOUNT_RULES` to re-read
  everything; a value its own ad no longer states is cleared.
- **Employers' Impressum** (`hub/employer_sites.py`, `POST /hub/employers/sites/check`,
  daily at 15:23 UTC — `.github/workflows/hub-employer-sites.yml`, ELI-30). The
  last contact fallback: website from the ads (text + BA `externeURL`) →
  Impressum (same `SiteFetcher`) → kept only when `names_firm` holds. Phone,
  VAT id (DE/ATU/CHE) and register (HRA/HRB, Austrian FN) go on the
  `hub_site_checks` row (`hub_company_id` set); website, VAT and register are
  backfilled onto `hub_companies` only where empty. Employers a workspace
  adopted come first (`linked_employers`: each workspace's links read in its
  own pinned session, RLS — 2026-11-18 only 1 of 206 had ever been read),
  then those no ad names a person for; sole traders are never checked.
  Measured 2026-11-11:
  164/1,000 employers verified, 140 with a phone.
- **Workspaces' companies ↔ Markt** (`companies/market.py`, ELI-33): daily
  (`hub-company-links.yml`, 05:53 UTC, and in the weekly chain's
  `hub_daily.py` → `POST /hub/company-links/auto`) a company is linked to its corpus rows ONLY where
  the normalized name AND the town (its location, else its managers' town or
  postcode) match — one receipt per link through `verify_and_commit`, which
  does not commit: the caller does. Linked, the company page and the manager
  page show the employer's open jobs and its careers page.
- **Workspace companies' own Impressum** (`companies/impressum.py`, ELI-39):
  daily after the linking (`hub-company-links.yml` → `POST /hub/companies/impressum/check`,
  machine-only). For a company no verified Markt row answers for: website =
  its own `domain`, else its contacts' company mail domains (no freemail) →
  the employer check's `fetch_impressum` + `parse_impressum` → `names_firm`.
  Kept on `companies.impressum` (tenant row, never `hub_*`) only through
  `verify_and_commit`: named as operator, every value on the fetched page, a
  DE VAT id passing its check digit (`valid_de_vat`). The parser reads a value
  only when unambiguous: two different valid VAT ids, or two different
  registers of one kind, read as nothing. `company_switchboards` serves Markt's
  reading first, else this one; `GET /companies/{id}/register` feeds the
  Mandate's Stammdaten. **Website finder** (`companies/website_search.py`,
  only with `ELIGO_SEARCH_API_KEY`): when the own candidates are none or gave
  `not_named`/`no_impressum`, name (+ town) + "Impressum" goes to the Brave
  Search API; result domains (`hub.domains.search_usable`: `_usable` minus
  directories, registers, social networks — `_DIRECTORIES`, applied to search
  results ONLY, never to a domain the workspace holds) are tried AFTER the own
  ones through the same checks. Kept on `impressum.search` (once per 90 days or
  on a rename; a failed search after a day; a read cut short keeps its answer
  as `pending`), `found_by: "search"` on the reading, "found by web search" in
  its provenance. Paced 1 req/s, budget per request (`?search=`, default
  `limit`), spent before the await and reserved for companies due only for the
  finder (their own sites are not re-fetched); a search error is "no
  candidates". httpx's request-URL log lines for the search host are dropped —
  the query is a workspace's client list.
  After each run the job prints "Unternehmen gesamt" from the read-only
  `GET /hub/companies/impressum/totals` (machine-only): every workspace's
  companies with a VAT id or register (Markt first, else their own), the open
  ones by stored outcome, sole traders; a failed read warns, never fails.
  A second line, "Unternehmen ↔ Markt gesamt", shows the Markt side step by
  step: linked → employer site checked by Markt → verified reading → VAT
  id/register ("aus Markt"), so a low "aus Markt" names its own cause.
- **The shared corpus holds public facts — persons only as a public source named
  them.** A contact person in a public job ad may be stored in the corpus as
  published, with provenance (posting/URL + fetch time); do not redact it.
  Tenant-sourced or enriched person data (imports, CVs, provider emails/phones,
  LinkedIn/XING) never enters `hub_*` — it lives in `managers`/`candidates` with
  the Art. 14 flow. See ARCHITECTURE.md RULE 2.
- Erasure in a re-ingesting system needs a **suppression list, not a delete**: the
  next crawl re-inserts a deleted row. Built as `hub_suppressions`
  (`domain/hub/suppression.py`); every new corpus writer must consult it. See ARCHITECTURE.md §3.
- The same holds inside a workspace: `domain/erasure/` erases a candidate or a
  contact and writes `tenant_suppressions` (HMAC under `ELIGO_SUPPRESSION_KEY`).
  **Every new path that creates a candidate or a manager must call
  `erasure.guard_readd` (by hand) or `erasure.import_guard` (bulk).**
- **"Kandidat löschen"** (ELI-72, `candidates/archive.py`, migration 0089):
  to the user it IS deleting. `POST /candidates/{id}/archive` (admins only,
  ELI-27) sets `candidates.archived_at` + `archived_by_*` through
  `verify_and_commit` (receipts name field and ids, never a name); a second
  archive keeps the first date. From then on the person is gone from every
  read: `get_candidate` → None/404, and every list filters on `archive.live()`
  (candidates) or `archive.not_archived(col, tenant)` (rows pointing at one:
  processes, follow-ups, notes, proposals) — list, count, competing
  employers, `/search`, matching (never matched), `/pipeline/*`,
  Wiedervorlagen, mandate feedback, the manager's notes, proposals, reporting
  pool count, cover sheet, notices, interviews, the MCP actions.
  **A new read of candidates must filter too** — add it to `PATHS` in
  `tests/test_candidate_archive_hidden.py`. Imports never revive one: the ATS
  import skips an archived source id or address (`candidates_archived` in the
  summary), the file import plans it as a skip ("gelöscht"), and creating
  the address again by hand or from a CV answers 409 `{code: "archived"}`.
  `POST /candidates/{id}/restore` (admins, API only, no UI) undoes a mistake.
  **Retention, enforced by code:** the daily `candidate-retention.yml` calls
  the operator endpoint `POST /candidates/maintenance/purge-archived`
  (`ELIGO_INGEST_TOKEN` only), which erases, workspace by workspace under RLS,
  every candidate archived > 180 days ago through `erasure.erase_candidate`
  (reason `retention`, fingerprints as usual). **It needs
  `ELIGO_SUPPRESSION_KEY`**: without it it erases nobody — green with a
  warning (`key_missing`) while nothing is due within 30 days, then 503 and a
  red run. Set the key within 180 days of the first archive or the promise in
  the dialog is broken. The "sofort endgültig (Art. 17)" checkbox
  in the same dialog is the existing erasure, unchanged.
- **"Nicht mehr kontaktieren"** (ELI-32, `erasure/do_not_contact.py`):
  `do_not_contact_at` + a reason CODE on `managers`/`candidates`, set by a
  note saved with `do_not_contact: true` (same transaction, one receipt naming
  the note) or by the candidate's "Nein" in the opt-in mail; undone by
  `DELETE /{managers|candidates}/{id}/do-not-contact`. The record stays; the
  Leads list shows it never due, the Wiedervorlage and Markt drop it, an Art. 14
  notice is refused. **A new list of people to contact must filter on it.**
  The confirmation mail (`…/do-not-contact/confirmation`, and
  `send_confirmation` on an erase) uses the notice sender, on a click only;
  the erase reads the address before wiping and mails after the commit, its
  receipt naming the erasure request — never the person or the address.
- **"Kein Interesse"** (ELI-60) is a SALES status, not the mark above:
  `managers.no_interest_at`, set when a lead (stage `bus_dev`) gets a call
  with outcome `not_interested` (one receipt naming the call), cleared by
  `DELETE /managers/{id}/no-interest` ("Wieder als Lead aufnehmen"). The
  record, calls and notes stay; `call_list.contacts` hides them unless
  `no_interest=true`; the Markt card shows them; `create_manager` for a
  public-web lead the call list's `_existing_manager` recognises as such a
  person answers 409 `{code: "no_interest"}` instead of a second record.
- **"Entfernen"** (ELI-66) hides a lead BY HAND on the same `no_interest_at`
  — never a delete: `POST /managers/{id}/remove {reason, note?}` sets it
  (an earlier date is kept) plus `removed_reason` (`agency` · `not_relevant`
  · `other`) and `removed_note` (migration 0083); one receipt naming the
  code, never the words; 409 `{code: "not_a_lead"}` for a vetted manager;
  the ELI-60 restore clears all three. A hand edit of a manager (`PATCH
  /managers/{id}`, now also name, `company_id` — own companies only, 422
  otherwise — XING, address) goes field by field through
  `verify_and_commit` as `human_verified`, the recruiter as provenance.
- **Leads entered by hand** (ELI-65, `POST /managers/leads`,
  `managers.service.create_manual_lead`): the only path besides Markt that
  creates a `bus_dev` row. Job (`managers.lead_job_title`, migration 0084) ·
  name · title · company NAME (the workspace's own by `companies.find_existing`,
  else created like "+ Unternehmen") · e-mail · number · source link.
  `source=third_party_source` (Art. 14 owed), `source_detail` = the link or
  "von Hand angelegt"; a LinkedIn/XING link is also the profile. The same
  person at that company (`call_list._existing_manager`) answers 409
  `{code: "lead_exists", manager_id, stage}`; erased people are refused
  before any company is created. One receipt, references only.
  `Manager.manual_lead` / the Leads row's `manual` mark it; `lead_jobs` lists
  the job first. ELI-78: `company_id` on the body (the company page's
  "+ Lead") pins the lead to that company — own only, else 422. Managers
  added any other way never enter Leads on their own; ELI-78's
  `POST /managers/{id}/to-lead` ("Zu Leads", the reverse of promote) moves
  one by hand, only while `lead_blockers` finds nothing: not imported
  (`external_source`), no interaction and no `last_contact_at`
  (`has_contact`), no mandate (`jobs.manager_id`, `has_mandate`) — else
  409 `{code}`. Stage only; provenance stays; one receipt, references only.
  The company page's `can_be_lead` says where it is offered.
  ELI-77: `profile_url` (a pasted LinkedIn `/in/`·`/pub/` or XING
  `/profile/` link, 422 otherwise) goes to `linkedin_url`/`xing_url` in one
  spelling (`managers/profiles.canonical_url`). Before the name rule,
  `held_profile` compares `profiles.profile_key` (host, case, query,
  encoding folded) against every stored profile in the workspace — ANY
  company — and answers the same 409 with `match: "profile"` (`"name"`
  otherwise). The name is prefilled in the browser from the link's slug;
  nothing ever fetches the profile (RULE 1).
  ELI-73 `POST /managers/leads/prefill {url|text}` (`managers/prefill.py`)
  fills the form from a job ad — a PROPOSAL, writes nothing, opens nothing.
  A link → `hub/posting_links.posting_ref` (the inverse of
  `source_detail_url`) → the indexed `(source, external_id)`; NOT
  `source_url` (unindexed — a partner-board copy gets the paste path).
  Found: title, employer, `is_agency` (`staffing_name`, marked not
  hidden), and the people the ad names — `hub/contacts` rules on the
  `hub_suppressions`-redacted text plus `hub_ad_contacts` found by the
  verified model pass (minus `rules.names`). Not found → `not_in_corpus`;
  pasted text → the same rules, no model call, title only from a line that
  plainly is one. People THIS workspace erased are dropped
  (`person_guard`); erasures without a key → nobody proposed. Saved with
  `from_pasted_text` → `source_detail` "aus eingefügtem Anzeigentext".
  ELI-81 lead checklist (`managers/checklist.py`, no table): Kontaktanfrage
  (`contact_request`) · Anruf (a call — business/client/conversation — not
  `not_reached`/`voicemail`) · E-Mail Vorstellung (`intro_email`) · Profile
  gesendet (`profiles_sent`) · FollowUp (`follow_up`, or a DONE Wiedervorlage),
  each the earliest entry with its author. `POST /managers/{id}/checklist/{step}`
  files ONE ordinary note through `log_interaction` (201; already ticked → 200,
  nothing written); there is no untick. The three new kinds are contact
  (`CONTACT_INTERACTION_KINDS`, so Kontaktpunkte). Leads rows carry `checklist`.

Full rules, data classification, and the GDPR/SOC 2 obligation map live in
[`ARCHITECTURE.md`](../ARCHITECTURE.md) at the repo root. Read it before changing
where data lives.

---

## 3. Per-domain file convention

Every domain package under `app/domain/<name>/` has exactly:

| file | responsibility |
|------|----------------|
| `models.py`  | SQLAlchemy ORM (system-of-record tables). Compose `IDMixin`, `TenantMixin`, `TimestampMixin`. |
| `schemas.py` | Pydantic v2 request/response contracts. `model_config = ConfigDict(from_attributes=True)` for read models. |
| `service.py` | Business logic. No FastAPI imports. Takes/returns models + schemas. |
| `router.py`  | `APIRouter` exposing the service. Thin. |

Shared primitives live in `app/domain/common/` (`mixins`, `enums`, `types`).
Cross-domain enums (`PipelineStage`, `ApplicationStatus`, `MatchStrength`,
`ConfidenceSource`, `ReceiptAction`, `WorkPermitStatus`, `DocumentKind`,
`EmploymentForm`) belong there.

Three domain facts worth knowing before you add a field:

- **`pipeline`** holds both resolutions of a process: `applications.stage` is
  the coarse Kanban position, `process_steps` the tracker's nine steps with
  their dates and verdicts, and the stage is DERIVED from the steps.
  `application_assessments` is the Kandidatenauswertung — keyed on the
  application, because the same person against another Muss-Profil is a
  different fit.
- **`documents`** stores every file a candidate has with a `kind`
  (cv · transkript · zeugnis · zertifikat · coversheet · sonstiges). "The CV" is the newest
  file *of that kind*; before the column it was simply the newest file.
- **`atsimport`** is the seam to a customer's own system: `connectors/base.py`
  holds the neutral records (`SourcedCompany/Manager/Job/Candidate`) and the
  `AtsConnector` protocol, `connectors/<vendor>.py` the one system's auth,
  queries and parsers, `factory.py` the registry. `import_export(..., source=)`
  writes that key onto every row, which is how a second run recognises its own
  output and how two systems can feed one workspace without colliding. Adding
  one = a module plus a line in the factory; nothing else changes, including
  the settings screen.
  ELI-104 (one-off aiFind migration): a FULL requested run also reads each
  candidate's `telephones`/`career`/`workingExperiences`/`education_history`,
  their notes (`contactNotes` with the candidate id → `manager_interactions`
  with `candidate_id`, raw category, `actor_name` = source author) and their
  files. Candidate fields are only FILLED where empty — an import never
  overwrites a recruiter's value. Files come after the records
  (`atsimport/documents.py`, optional `DocumentSource.iter_documents`): only
  onto a live candidate held under that source id, never twice
  (`candidate_documents.external_source/external_id`, migration 0090),
  PDF/DOCX/DOC/TXT ≤ 15 MB with a magic-byte check, token only to the own
  host, committed per file, stopped by `document_budget_mb` /
  `document_minutes` (run-imports query, workflow_dispatch inputs) — the
  next requested run continues. Kind by FILE NAME (aiFind's `isCV` is
  unreliable): Zeugnis → Zertifikat → CV words → source YES-flag → sonstiges;
  a lone PDF/DOC(X) is the CV. `GET /candidates` carries `has_cv` (list only).
  Imported CVs are read by `documents/cv_batch.py` through the machine-only
  `POST /candidates/maintenance/parse-imported-cvs` — MANUAL
  (`cv-parse.yml`, workflow_dispatch, no schedule), each CV once
  (`candidate_documents.extracted_at`), ~1 s apart. Grounded value + EMPTY
  field → `verify_and_commit` (receipts; low confidence → review); another
  value already there or not in the text → an `enrichment_records` review
  row, never a write. No LLM (heuristic extractor) → nothing read or marked.
  ELI-111 `documents/cv_skills.py` (`scripts/cv_skills_replace.py`, list
  only unless `--apply`): an imported candidate's `skills` = the CV review
  row's items the CV text names (`_skill_in_text`), through
  `verify_and_commit`; the import's list moves to `candidates.source_skills`
  (migration 0092 — raw data, not shown, never matched). No LLM call.
- **`companies/merge.py`** (ELI-79) "Unternehmen zusammenführen":
  `GET|POST /companies/{id}/merge-into/{target_id}` (preview · merge). One
  transaction: `managers.company_id`, `jobs.client_company_id` and
  `hub_company_link.company_id` are re-pointed (people keep provenance and
  Art. 14 state; notes, phones, follow-ups hang on the person), empty target
  fields are filled, a person's Lead/Kunde decision only where the target has
  none, the source is deleted. Its identity goes to
  `companies.merged_identities`, which `find_existing`, the file import's
  name index, the ATS import's `(source, external_id)` lookup and
  `erasure.employer_names` read — so the duplicate does not come back and an
  erased person stays held back under the old name. Receipts on both ids
  (`recruiter_company_merge`), references only. Self → 422, another
  workspace's → 404. A new table referencing `companies.id` must be added
  to the merge, or the merge's FK delete fails on Postgres.
- **`followups`** (ELI-44) are Wiedervorlagen: one row per dated to-do on
  exactly one person (`manager_id` — Leads are managers — or
  `candidate_id`, check constraint), open until marked done. Not a column
  on `manager_interactions`: a note is what happened, a follow-up what is
  still owed. `dates.suggest_dates` reads German date phrases out of a note
  ("Anfang Februar" → first working day, a past month → next year;
  ELI-48 adds quarters "Q1"/"im ersten Quartal" and bare weekdays) for
  `POST /follow-ups/suggest`; it writes nothing — the UI offers, a person
  confirms. Delete is admin-only (ELI-27); anyone marks done. The ELI-22/38
  call-back date (`manager_interactions.next_action_at`) is separate and
  unchanged. ELI-82 is the one follow-up made WITHOUT a click: when
  `pipeline.set_step` sets or clears the DONE date of `vorgestellt` (a
  planned date does not count), `followups.service.sync_presentation`
  keeps one row per process (`follow_ups.application_id`, migration 0087,
  origin `process`) — "Feedback Kunde zu <Kandidat> einholen (<Mandat>)"
  on the mandate's `manager_id`, else the candidate, due
  `dates.add_working_days(<Berlin day>, 2)`. Re-dating moves it, clearing
  removes it while open; a done one is never touched. Erasing the
  candidate deletes it with the process.
- **`activity`** (ELI-15, ELI-64) is Tracking: `kpis.py` defines every KPI
  (label, source, group, unit) and the Prozess funnel; `service.py` counts
  each one LIVE from the row that records it — notes (`manager_interactions`,
  spellings derived from `normalise_interaction_type`), leads (`managers`
  created as `bus_dev`, `created_by_user_id`), mandates (`jobs` minus
  imports), `companies.framework_contract_on`, and Umsatz = sum of
  `applications.fee_eur` over deals whose Vertrag step is dated in the
  period, attributed to that step's author. `CreatedByMixin`
  (`common/mixins.py`) fills `created_by_*` from `current_actor_var` at
  insert, so every create path is attributed without remembering to —
  on `managers`, `jobs` and (ELI-69, migration 0086) `companies`. Imports
  write inside `core.context.unattributed()` and stay NULL. ELI-69 shows it
  as "Angelegt von" and filters `/managers`, `/hub/call-list/contacts` and
  `/companies/overview` by `created_by=<user id>|me` (`common/creators.py`;
  choices: `/managers/creators?stage=`, `/companies/creators`, per
  workspace); ELI-83 does the same for mandates (`JobRead.created_by_*`,
  `GET /jobs?created_by=`, `/jobs/creators`). Older rows: `scripts/backfill_created_by.py` copies the actor
  of a CREATION receipt only (hand lead, Markt adoption), else NULL. Goals
  (`activity_targets`): workspace default, one consultant's, or a group's
  (`members`, ≥2), each optionally `valid_from`; before that date there is no
  goal, not a goal of 0. `tracking_preferences` = each person's Cockpit tiles.
  ELI-74 `GET /activity/tracking/team` (admin only): `count_by_author` runs
  each Business/BD KPI's own query grouped by its author column — one query
  per KPI, never a second formula; rows = `members` the browser sends
  (Clerk) ∪ activity ∪ own goals, zeros included; goal own else default;
  shared goals are group rows.
- **`presentation`** (ELI-20) renders the Kandidatenprofil a client
  receives: `GET /candidates/{id}/cover-sheet?variant=cover|cover_cv|
  cover_cv_references|anonymous` (+ `/preview`, which lists empty sections,
  files left out and unset CI, and writes nothing). `service.compose`
  decides what is on the page — fields copied 1:1, an empty one leaves its
  row off, never a model's sentence; anonymous = initials, name and current
  employer masked in the prose, nothing attached. `render.py` only draws
  (ReportLab, embedded Montserrat under OFL — no system libraries); CV /
  Zeugnis / Zertifikat PDFs are appended with pypdf, a non-PDF is named in
  the preview and skipped. Each download is a disclosure: one READ receipt,
  ids and variant only. The CI is `workspace_branding`, one row per
  workspace, admin-edited (`/branding`, `/branding/logo`, and ELI-55's
  `/branding/header-icon` — the cockpit header mark; an SVG is rebuilt by
  `service.sanitize_svg` from an allow-list, served with a deny-all CSP) —
  never env vars.
- **`jobs`** carries the Briefing-Bewertung (ELI-47): `jobs/briefing.py`
  is the ONE definition of the ten briefing points (Aufgaben · Muss · Kann ·
  Gehaltsrahmen · Standort/Remote · Startdatum · Teamgröße · Ansprechpartner
  · Prozess · Grund der Vakanz), plain code — a point is geklärt when its
  field holds a real value. `JobRead.briefing` = `{done, total, missing}`;
  the frontend only labels the keys. `tasks`, `nice_to_have_skills`,
  `start_date`, `team_size`, `interview_process`, `vacancy_reason` (0079)
  are free text / a list, edited through the verified `update_job`, and
  never matching inputs. Tenant data; `interview_process` may name client
  staff, and erasing a manager does not rewrite these texts (same as any
  other job text).
- **`candidates`** carries the Qualifikationsgespräch set:
  `industries` (plural — the single `industry` column is gone from the code),
  `employment_form`, `salary_minimum` next to `salary_expectation`,
  `profile_summary`, `interview_availability`, `other_processes` and
  `other_process_companies`.

Portable column types are in `common/types.py`: `JSONDict`/`JSONList` are
`json` on Postgres, `JSONBDict`/`JSONBList` are `jsonb`, both TEXT on SQLite.
Production has both; a new column uses the type its migration creates.
`scripts/schema_drift.py` (CI job "Backend · upgrade from main") fails when
a PR's migrations and its model changes disagree. Embeddings are JSON lists in the
scaffold; swap to a `pgvector` `Vector` column in the Postgres profile.

---

## 4. How to run

```bash
pip install -e ".[dev]"      # ".[postgres]" adds asyncpg + pgvector
python -m app.seed           # optional demo data
alembic upgrade head         # apply DB migrations (reads ELIGO_DATABASE_URL)
uvicorn app.main:app --reload
pytest                       # tests (SQLite, no external deps)
```

**Schema.** Fresh databases are bootstrapped by `create_all` on startup (it reads
the current model metadata, so new columns are included). Existing databases
(e.g. Supabase) are evolved with **Alembic migrations** in `migrations/versions/`
— `create_all` never alters an existing table. Adding/altering a column: change
the model, then `alembic revision -m "…"` (autogenerate compares against
`Base.metadata`) and `alembic upgrade head`. Migrations are idempotent w.r.t.
`create_all` (they skip columns that already exist). The Dockerfile runs
`alembic upgrade head` before the server on every deploy.
`app/domain/registry.py` imports every domain's models so both `create_all` and
Alembic autogenerate see all tables — **update it when you add a domain.**

---

## 5. Adding a new domain

1. `mkdir app/domain/<name>/` and add `__init__.py`, `models.py`, `schemas.py`,
   `service.py`, `router.py` (follow §3).
2. Compose the mixins on every model; give it a `tenant_id`.
3. Import the new `models` module in `app/domain/registry.py`.
4. `include_router(...)` your router in `app/api/routes.py`.
5. If agents will modify your entity, they emit `ProposedChange`s with
   `entity_type="<name>"` and go through `verify_and_commit` — never a direct
   write.
6. Add a test.

---

## 6. Adding a new agent

1. Subclass `app.agents.base.Agent` in `app/agents/<name>.py`.
2. Implement `run(payload) -> AgentResult`. **No DB writes.** Emit
   `ProposedChange`s and/or `review_items`.
3. Override `postconditions()` with deterministic checks any write must pass
   (format, deliverability, allowed provenance, …).
4. Persist only via `agent.commit(session, result)` — it records receipts.