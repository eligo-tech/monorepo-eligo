# Eligo Labs · Frontend

React + TypeScript + Vite + Tailwind. The product surface is the **Cockpit** — a
dark, full-bleed dashboard that shows what the system noticed, where revenue stands,
which mandates are fillable, which placements are running, and what to do next.

## Run

```bash
npm install
npm run dev          # http://localhost:5173  (proxies /api → http://localhost:8000)
npm run build        # type-check + production build
npm run lint         # tsc --noEmit
```

Without `VITE_CLERK_PUBLISHABLE_KEY` the app runs in no-login demo mode. To see
the cockpit while a Clerk key is present in `.env`, start it with the key blanked:
`VITE_CLERK_PUBLISHABLE_KEY= npx vite --port 5199`.

## Architecture

Feature-first. Each surface is a self-contained folder under `src/features/`; shared,
cross-feature building blocks live in `src/components/`. Nothing in `features/`
imports from another feature — shared code moves up to `components/` or `lib/`.

```
src/
├── App.tsx                     # landing page ↔ cockpit, by URL hash
├── features/cockpit/           # ← the product surface
│   ├── CockpitShell.tsx        # grid background, screen switch, hash routing (owns SCREENS)
│   ├── CommandBar.tsx          # workspace mark (ui/WorkspaceMark: branding header icon, else Eligo) + wordmark, search, status chips, Clerk controls
│   ├── GlobalSearch.tsx        # ELI-52: the search box — `/search` dropdown (Kandidaten · Mandate · Unternehmen · Leads & Manager), opens `#<screen>/<id>`; on Mandate it filters the list instead
│   ├── Navigator.tsx           # arrow cluster: ←/→ screen, ↑/↓ section, + keyboard
│   ├── useHeaderIcon.ts        # ELI-55: the workspace header icon from /branding/header-icon
│   ├── screens/                # CockpitScreen · MarktScreen · ContactListScreen (Leads) · CompanyScreen (Unternehmen) · ManagerScreen · JobsScreen (Mandate)
│   │   ├── ContactsPanel.tsx   # Markt "Ansprechpartner": people a company's public ads name → adopt
│   │   ├── MandateEditor.tsx   # "Mandat bearbeiten" — the Suchprofil, from the Mandate list
│   │   ├── MandateView.tsx     # the per-job workspace ("Mandat & Kandidatensuche")
│   │   ├── mandate/            # its nine panels (Stammdaten · Feedback · Aktivität · …); LinkedInSearchPanel (ELI-51): terms from the mandate → a people-search link the recruiter opens + a drafted message to copy — Eligo never fetches LinkedIn, never sends
│   │   └── kandidaten/         # KandidatenScreen · CandidateDrawer · DossierEditor · CvUploadModal · AttachmentsPanel · CoverSheetDialog (ELI-20 Profil-PDF; its CI is BrandingPanel in Einstellungen)
│   ├── sections/               # SignalsPanel · Revenue (01) · Process (02) · NextActions · JobScoring (03) · Competition (04)
│   ├── ui/                     # primitives.tsx · forms.tsx · Gauge · ProcessStepper · ScoreBar · Carousel
│   └── data/                   # types · mock (demo baseline) · adapters (DTO joins) · useCockpitData
├── components/                 # cross-feature UI (ui/Avatar, ui/LinkedInMark, …)
├── api/                        # client.ts (typed fetch) · types.ts (DTOs) · adapters.ts
├── hooks/useAsync.ts
└── landing/                    # marketing page, self-contained CSS
```

**Adding a screen** is one entry in `SCREENS` (`CockpitShell.tsx`) plus a component
exporting its section anchor ids. Hash routing, the navigator and keyboard paging
follow automatically.

**The cockpit has two views**, and both live on the same screen. `#cockpit` is
the whole book of business; `#cockpit/<jobId>` is one mandate — its Suchprofil,
its candidates, their assessments. The **MandateDrawer** on the left switches
between them: every mandate the workspace has, searchable, the ones with a
running process first. It lists `/jobs` merged with the process-derived
mandates, because a search with nobody in it yet is exactly the one you open;
it collapses to a rail and remembers that in `localStorage`.

The hash carries one id or several: `#cockpit/<id>` is one mandate's
workspace, `#cockpit/<id>,<id>` the overall view narrowed to a shortlist
ticked on the Jobs screen. The narrowed view renders the SAME sections with a
filtered `mandates` list rather than a second "filtered cockpit" to keep in
step. The hash carries the choice so a per-job view
can be sent to a colleague (`resolveScreen` takes the part before the slash,
`resolveDetail` the part after). The section order follows
`data/design/cockpit_update.html`: 01 Umsatz → 02 Laufende Prozesse (grouped by
mandate) → Nächste beste Aktionen → 03 Jobscoring → 04 Wettbewerb. Above all of
them sit the **Wiedervorlagen** (ELI-44, `followups/FollowUpsSection.tsx`):
the workspace's open follow-ups, overdue (coral) → heute → demnächst, each
linked to its person with "Erledigt" and "In Kalender" (.ics built in the
browser, `ui/followUps.ts`); the count due today is the badge on the Cockpit
entry of the section picker. The same list per person sits on the manager
page, the Leads row and the candidate's notes (`followups/PersonFollowUps`);
after every call or note, `followups/NoteFollowUpOffer` offers a Wiedervorlage:
the date the note names ("Wiedervorlage am … anlegen?"), or — no date in it
(ELI-48) — the form with a week out and the note as the to-do, editable;
nothing is created without the click.
`followups/` fetches; `ui/FollowUp*.tsx` stay presentational.

**Screens are ordered as a drill-down** — `cockpit` → `kandidaten` →
`kandidatenwelt`: the whole book of business, the pool it draws on, then one
candidate's world. ←/→ moves between them; the URL hash names the active one.

The client-side funnel runs `markt` → `leads` / `companies` → `managers` →
`mandate` (ELI-23, ELI-29).
Markt searches the shared corpus; on a company card "Ansprechpartner" lists the
people its public ads name, and adopting one creates the company and a
`managers` row with `stage = bus_dev`, provenance (the ad URL) and the Art. 14
flag. **Leads** lists only those bus-dev contacts — never imports or people
added through "Manager hinzufügen" — plus the leads entered with "+ Lead"
(ELI-65, `leads/NewLead.tsx`: Job · Link zur Anzeige/LinkedIn · Name ·
Jobtitel · Firma · E-Mail · Nummer → `POST /managers/leads`; marked
"manuell", the job on the row and the manager page; a 409 offers the person
already held), with phone, e-mail, LinkedIn/XING (stored profile, else a
people search) and the adoption date. After the first contact "Zu Managern"
promotes the record to the Manager screen. ELI-69: Leads, Manager and
Unternehmen rows carry "Angelegt von <Name>" (`ui/createdBy.tsx`; nothing
when unknown, "Angelegt von: unbekannt" on the lead/manager and company
page) and an "Angelegt von" filter (Alle / Ich / each creator here —
`data/useCreators`), filtered by the server. **Unternehmen** (`CompanyScreen`,
ELI-33) lists EVERY company of the workspace — Alle / Kunden (≥1 manager) /
Leads (≥1 bus-dev contact, or taken from Markt with "Übernehmen" and no
contact/manager yet — `markt_lead`, ELI-31; the Markt card then links
"✓ Lead · öffnen" to `#companies/<id>`); not `is_client`, which imports set on every row —
unless a person set Lead / Kunde (ELI-43: "+ Unternehmen" with Name · Ort ·
Website · Status, or the Status switch on the company page; `status` on the
row, backed by a committed `is_client` record) — then that decision wins;
a create with Name + Ort links the same-name same-town Markt employer at once,
a duplicate answers 409 and the form offers "Vorhandenes Unternehmen öffnen" —
and one page per company (`#companies/<id>`): managers, leads, mandates, the
Impressum switchboard, the open jobs in Markt and the careers page
(`companies/market.py`; also in the manager page's sidebar), "Manager hinzufügen", and "Zu Managern" on each lead row (ELI-68).
ELI-78: next to "Manager hinzufügen" sits "+ Lead" (`NewLead` with the company
fixed, `company_id` sent); `#companies/<id>/lead` opens the page with it — the
Markt card's "Lead anlegen" after "Übernehmen", and the ContactsPanel when no
ad names a person. A manager added by hand nobody has spoken to carries
"Zu Leads" (`can_be_lead`), and the "+ Lead" 409 for such a manager offers it.
ELI-79 (`screens/CompanyMerge.tsx`, pure parts in `ui/companyMerge.ts`):
"Personalberatung ja/nein" with "Ist (k)eine Personalberatung" and "wieder
wie im Markt" (this workspace only; Markt's "Personalberatungen ausblenden"
follows it), and "Mit anderem Unternehmen zusammenführen" — search the
company to keep, a preview of what moves (people with the same name at both
are named, never merged), "Zusammenführen", then the kept company opens.
ELI-77: "+ Lead" starts with "LinkedIn-/XING-Profil": `leads/profileLink.ts`
reads the name from the link's slug only (trailing ids and degrees dropped,
umlauts kept as written — "mueller" is never guessed to "Müller", a single
word is not split) and `withProfile` fills the name field only while it is
empty or still holds that prefill. Nothing is fetched; the 409 says
"schon mit diesem Profil gespeichert" for a profile match.
ELI-73: "Aus Anzeige übernehmen" sends the ad link to `/managers/leads/prefill`
(looked up in Markt, never opened); not in Markt → "Diese Anzeige ist nicht im
Markt – Text der Anzeige hier einfügen" and a textarea ("Text auslesen").
`leads/adPrefill.applyPrefill` fills only EMPTY fields; several people named →
the recruiter picks one; an agency's ad is marked. Nothing is saved before
"Lead anlegen"; pasted text sends `from_pasted_text`.
ELI-81: `leads/LeadChecklist.tsx` — five boxes (Kontaktanfrage · Anruf ·
E-Mail Vorstellung · Profile gesendet · FollowUp) on the Leads row and, with
who/when written out, on the manager page; derived by the backend from the
notes. An open box is a button that files one note; a ticked box only shows
who/when on hover — nothing is unticked.
An unlinked company with same-name Markt sites elsewhere shows them for a
person: "Das ist unser Unternehmen" (the other sites shown are ruled out),
"Alle davon" (a chain), "Keiner davon"; a link can be undone. Filter "Zu prüfen". Company names on the manager page
and in Leads link there; `#managers/<id>` opens a manager.
**Mandate** (key `mandate`, `JobsScreen`) are the workspace's own jobs.
ELI-83: the list opens on "Aktiv" and remembers the status chip and the
"Angelegt von" filter per browser (`hooks/useRemembered.useRememberedChoice`,
an invalid stored value falls back); an "Angelegt von" column shows who
brought each mandate in. "Laufende Prozesse" and the MandateDrawer show only
active processes — live mandates, nobody rejected (`data/adapters.activeMandates`);
the drawer hides inactive mandates and leads behind "Inaktive & Leads zeigen",
a picked shortlist keeps its mandates, the single-mandate view its full history.
Retired hashes still land: `kontakte` → `leads`, `jobs` → `mandate`;
Workspace, Projekte and Anrufen → `leads`, so old links still land somewhere.
**Tracking** (`TrackingScreen`, key `tracking`, back in the menu since ELI-64)
shows everything from `GET /activity/tracking`: 01 Business (Umsatz = Honorar
of deals whose Vertrag step is in the period, plus the people's goals —
shared by a group or starting on a date), 02 Business Development
(Kontaktpunkte, Business Call oder Meeting, Leads, Rahmenverträge, Mandate),
03 Prozess (n of m + median days per transition, blank — never 0 % — when
nobody was in a step). Per Woche/Monat/Quartal and per consultant. Pieces in
`tracking/` (`TrackingParts` draws, `trackingMath` does the arithmetic). The
Cockpit shows the tiles each person chose (`tracking/CockpitTracking`,
stored per person via `/activity/preferences`; default Umsatz · Business
Calls · Leads). Admins also see the **Team-Übersicht** (ELI-74,
`tracking/TeamOverview`, `GET /activity/tracking/team`, admin-only): every
Clerk member plus anyone with activity, one row each, the Business/BD KPIs
with % of their own goal else the Team-Standard ("—" when it cannot be
computed), shared goals as group rows; a row opens that person's view.
Goals are set by admins in Einstellungen › Tracking-Ziele
(`TrackingGoalsPanel`). The Honorar is typed on the Vertrag step
(`StepEditor`), the Rahmenvertrag date on the company page
(`FrameworkContractLine`).

### Parked surfaces

What remains of the previous light-themed four-tab CRM. They are **unrouted but
still compiled** — kept so each can be restyled and re-added as a cockpit
screen. Don't delete them, and don't import from them into `features/cockpit/`.

The inventory, in full, because a partial one invites exactly the wrong
conclusion — every file below is reachable from no route, so "nothing imports
it" is the normal state here, not evidence that it is dead:

| parked | reached from |
|---|---|
| `features/matching/MatchingView.tsx` | nothing — entry point of its tab |
| `features/pipeline/PipelineView.tsx` | nothing — entry point of its tab |
| `features/reporting/ReportingView.tsx` | nothing — entry point of its tab |
| `features/reporting/PieChart.tsx` | `ReportingView` |
| `components/Sidebar.tsx`, `components/TopNav.tsx` | nothing — the old chrome |
| `components/Breadcrumb.tsx` | `ReportingView` |
| `data/pipeline.ts` | `PipelineView` |
| `data/reporting.ts` | `ReportingView` |

Three further files are parked *and* orphaned — nothing references them, not
even the views above, and they are written against the legacy `brand.*` /
`ink.*` / `accent.*` palette rather than the cockpit tokens:
`components/ui/SkillBadge.tsx`, `components/ui/VerificationScore.tsx` and
`features/cockpit/screens/PlaceholderScreen.tsx` (obsolete since every nav
section acquired a real screen). They are the only genuine deletion candidates
in `src/`; they are kept pending a decision, not by oversight.

`src/i18n/coverage.test.ts` holds the same set in its `EXCLUDED` list and is the
machine-checked copy — parked surfaces are deliberately not translated, so that
list and this table must be changed together.

`features/candidates/` is **gone** — it became `cockpit/screens/kandidaten/`
(Kandidaten was the first surface converted). Its inputs moved to `ui/forms.tsx`;
its data logic (patch building, validation, CSV export, skill filtering) was carried
over unchanged. That's the pattern for converting the rest: move the folder, swap
the class strings for cockpit primitives, leave the logic alone.

### Landing page

`src/landing/` is the marketing page and stays self-contained (its own CSS, inline
styles, own `C` token object). It is **cockpit-styled** — same near-black ground,
44px grid, mint/gold/lavender semantics, Inter + JetBrains Mono — so the two
surfaces read as one system. Two inversions to keep in mind when editing it: `C.navy`
is now a *text* colour only (grounds are `C.surface`/`raised`/`inset`), and "deep"
shades are *lighter* than their base because contrast runs the other way on dark.

## Design system

All visual tokens live in `tailwind.config.js` — **use the token, never a raw hex.**

| Token | Purpose |
|-------|---------|
| `cockpit.{bg,inset,surface,raised}` | near-black, faintly warm surfaces (dark ↑ light) |
| `cockpit.{line,edge}` | hairline borders — `edge` is the hover/focus step |
| `cockpit.{text,dim,faint}` | text ladder: primary / secondary / metadata |
| `mint.*` | positive, done steps, PROGNOSE, live match scores |
| `gold.*` | potential, warnings, business-dev |
| `coral.*` | critical, blocked steps, `Vorstellen` |
| `lav.*` | approval / Freigabe |
| `bg-grid` + `bg-grid-cell` | the graph-paper overlay behind every screen |
| `shadow-panel`, `shadow-glow-*` | panel lift and gauge/ring bloom |

The legacy `brand.*`, `sidebar.*`, `accent.*`, `ink.*`, `page`, `line` tokens are
still there for the parked views — don't use them in the cockpit.

Conventions:

- **Mono is semantic.** Every number, all-caps label, chip, record reference and
  section hint is `font-mono`; names, headings and prose are `font-sans`. Both
  resolve through `--font-ui` / `--font-mono` CSS vars (`index.css`), so the
  one typeface (system grotesk "Heli" since ELI-55) is set in one place — never hard-code a font family.
  Mono digits are `tabular-nums` (set in `index.css`) so values don't jitter.
- **Every figure carries provenance.** Displayed numbers are `Figure` objects
  (`{ value, provenance, source }`), not bare numbers, and are rendered through
  `<Figure>` / `<Money>` from `ui/primitives.tsx`. Demo values get a `°` marker
  with the reason on hover. This is the product invariant — a figure the backend
  can't vouch for must never look verified. Use `live()` / `demo()` from
  `data/types.ts` when constructing one.
- Semantics are centralised: `scoreTone()` (ScoreBar.tsx) owns the ≥70 mint /
  ≥50 gold / else coral thresholds; `STAGE_TO_STEP` (data/adapters.ts) owns the
  pipeline-stage → process-step mapping; `FEE_RATE` is the single fee assumption.
  Don't re-implement these inline.
- Charts are hand-rolled SVG (`ui/Gauge.tsx`, `ui/MandateGraph.tsx`,
  `ui/CareerTimeline.tsx`). No chart library.
- **A chart about a person may only draw what the record supports.** The
  career timeline measures free-text CV dates — `2019`, `03/2019`,
  `seit Jan. 2021`, `heute`, `` — in `ui/careerSpans.ts`. It reads a bare
  year charitably (January for a start, December for an end) so `… – 2019`
  followed by `2020 – …` is not a phantom gap; it refuses to flag a gap two
  year-only dates cannot resolve; it ignores a gap of three months, which is
  a Kündigungsfrist; and it renders nothing at all below two readable
  stations. What it cannot place is counted and printed under the chart,
  never dropped.
- Icons: `lucide-react` only.
- **Language: the UI is bilingual, German and English.** Every user-facing
  string goes through `t()` from `src/i18n`, and the dictionary in
  `src/i18n/en.ts` is keyed by the **German string itself** — `t('Suchprofil')`,
  not `t('mandate.searchProfile')` — so a call site still reads as the sentence
  it renders and a missing translation falls back to German rather than showing
  a key. Add copy in German, wrap it in `t()`, add the English next to it;
  `src/i18n/dictionary.test.ts` fails the build if you forget, and also fails on
  a dictionary entry nothing asks for.
  - **`src/i18n/coverage.test.ts` is the one that catches the copy you never
    wrapped.** The dictionary test only sees `t()` calls; it cannot see a
    string that never became one, and that is how the first bilingual pass
    shipped ~110 German strings with a green suite. The codemod matched JSX
    text with `[^<>{}\n]*?` — single line, no embedded expressions — so copy
    broken across lines, interrupted by `{count}`, or inside a template
    literal was invisible to it. The coverage test enumerates the positions
    that are user-facing by construction (JSX text runs, the props and object
    keys that render, the static chunks of template literals) and requires
    each to be a `t()` call or listed in its `ALLOWED` set. It does not try
    to detect German: "Eigene Datenbank" has no umlaut and no function word,
    and a detector that misses it is worse than none.
  - Dictionary **values** are compared by nothing, so an escape that breaks
    in them is invisible to the suite. `'\u00d8 9 d to offer'` once became
    `'\\u00d8 9 d to offer'` in a rewrite and shipped as six literal
    characters next to a fee; `dictionary.test.ts` now rejects a backslash in
    any value.
  - Numbers and dates come from `src/i18n/format.ts` (`num` · `money` · `date` ·
    `time` · `dateTime`), never from a hard-coded `'de-DE'`. English is en-GB,
    day before month, so a date in a shared screenshot cannot be read two ways.
  - **A string that is compared or stored is not copy.** `WHO[].value` in
    `FeedbackPanel` becomes the `"Kunde: …"` prefix of a saved remark and stays
    German in both languages; only its label is translated. The same goes for
    anything in a `===`, a `case`, or a `localStorage` key.
  - The switch **reloads the page** (`setLang`). A re-render would miss
    module-level constants and the files that memoise — see the note in
    `src/i18n/index.ts`.
  - The landing page keeps its own `L(de, en)` pairs and its own toggle; it
    reads and writes the same stored language, so a choice made there survives
    into the cockpit.
  - Parked surfaces (`features/{matching,pipeline,reporting}`, `components/
    Sidebar`, `components/TopNav`) are deliberately **not** translated — they
    are compiled but unrouted.

## Data: mock floor, live overlay

`useCockpitData()` never returns null. `data/mock.ts` is the floor — the exact
figures from `data/design/*.png` — and live calls overlay the sections the backend
can serve, per section, so one failing endpoint degrades one section rather than
the screen. `state.live` says which sections are live and drives their header hints.

| Section | Source |
|---|---|
| 02 Laufende Prozesse | live: `/pipeline/processes` (per-step rows), else `/pipeline/board` joined to `/candidates`, `/jobs`, `/companies` |
| Kandidatenauswertung, Gehalts-Verdikt (per job) | live: `/pipeline/processes` carries both |
| 04 Wer sucht dieselben Profile | live: `/candidates/competing-employers` |
| `Ø N T bis Offer` | live: `reportingOverview().dwell` |
| 03 Jobscoring score | live: `matchJob(id)` per open mandate → mean of the top 3 that cleared hard filters |
| Jobscoring delta, `M %` | none — rendered as `—`, not invented |
| 01 Umsatz, Signale, Aktionen, market roles | demo — no revenue/signal/market model in the backend yet |

**Never fall back to invented rows.** The mock FLOOR above is the demo baseline
for sections the backend cannot serve, and every figure in it carries
`provenance: 'demo'`. That is not a licence to substitute fake *records* for
real ones: the Kandidaten screen used to render five hardcoded people on ANY
API error, which — in a product whose commonest failure is an expired session —
showed a recruiter strangers in their own pool, flagged only by a hint in the
section header. A failed call says so and shows nothing.

The backend's `PipelineStage` enum has 7 stages; the cockpit's process has 9 steps.
`STAGE_TO_STEP` maps `presented → 1`, `interview → 4`, `placed → 9`; pre-presentation
and rejected applications get no card. Widening the enum is a one-entry change there.

## Conventions

- TypeScript strict; no `any`. Props typed inline or via a local `interface`.
- Presentational components stay pure; no data fetching inside `ui/`.
- Match the surrounding file's idiom (functional components, named exports, Tailwind).
