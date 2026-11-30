// The main cockpit scroll: what the system noticed, then where revenue stands,
// then which mandates are fillable, then the live processes, then what to do next.
//
// Two views, one screen. "Gesamt" is the book of business; picking a mandate
// narrows everything to that search (MandateView). The choice lives in the
// URL hash — `#cockpit/<jobId>` — so a per-job view can be sent to a
// colleague instead of described to them.

import { t } from '@/i18n'

import { CompetitionSection } from '../sections/CompetitionSection'
import { JobScoringSection } from '../sections/JobScoringSection'
import { NextActionsSection } from '../sections/NextActionsSection'
import { ProcessSection } from '../sections/ProcessSection'
import { RevenueSection } from '../sections/RevenueSection'
import { SignalsPanel } from '../sections/SignalsPanel'
import { FollowUpsSection } from '../followups/FollowUpsSection'
import { CockpitTracking } from '../tracking/CockpitTracking'
import { MandateDrawer } from './MandateDrawer'
import { MandateView } from './MandateView'
import { cn } from '@/lib/cn'
import { useMemo, useState } from 'react'

import { api } from '@/api/client'
import { useAsync } from '@/hooks/useAsync'
import { NewMandate } from './NewMandate'
import { activeMandates, mandateFromJob } from '../data/adapters'
import type { CockpitState } from '../data/useCockpitData'
import type { ScreenKey } from '../CockpitShell'

export function CockpitScreen({
  state,
  mandateId,
  onSelectMandate,
  onGoToScreen,
}: {
  state: CockpitState
  /** The mandate in focus, from the hash. Null is the overall view. */
  mandateId?: string | null
  onSelectMandate?: (id: string | null) => void
  /** Jump to a neighbouring work surface (the design's compass). */
  onGoToScreen?: (screen: ScreenKey) => void
}) {
  const { data, live, loading, reload } = state

  // Every mandate the workspace has, not only the nine someone is running
  // on: choosing a mandate to work ON is exactly the case where the process
  // list is empty. `/jobs` is the full set; the process-derived ones carry
  // the candidate counts, so they win on merge.
  const [creating, setCreating] = useState(false)
  const { data: allJobs } = useAsync(() => api.jobs().catch(() => []), [])
  const { data: allCompanies } = useAsync(() => api.companies().catch(() => []), [])

  const mandates = useMemo(() => {
    const byId = new Map(data.mandates.map((m) => [m.id, m]))
    const companyName = new Map((allCompanies ?? []).map((c) => [c.id, c.name]))
    for (const job of allJobs ?? []) {
      const running = byId.get(job.id)
      if (running) {
        // The process feed carries no certifications; the job row does.
        byId.set(job.id, {
          ...running,
          certifications: job.required_certifications ?? [],
          status: running.status ?? job.status,
        })
        continue
      }
      byId.set(job.id, mandateFromJob(job, companyName.get(job.client_company_id) ?? null))
    }
    return [...byId.values()]
  }, [data.mandates, allJobs, allCompanies])

  // The hash carries one id or several, comma-separated: `#cockpit/<id>` is
  // one mandate's workspace, `#cockpit/<id>,<id>` the overall view narrowed
  // to a shortlist picked on the Jobs screen.
  const selectedIds = useMemo(
    () => (mandateId ? mandateId.split(',').filter(Boolean) : []),
    [mandateId],
  )
  const selection = useMemo(
    () => mandates.filter((m) => selectedIds.includes(m.id)),
    [mandates, selectedIds],
  )
  const mandate = selectedIds.length === 1 ? selection[0] : undefined

  // ELI-83: "Laufende Prozesse" shows what is still running — live mandates,
  // nobody rejected. A shortlist keeps the mandates the recruiter picked,
  // whatever their status; the single-mandate view keeps its full history.
  const running = useMemo(() => activeMandates(data.mandates), [data.mandates])
  const runningInSelection = useMemo(
    () => activeMandates(selection, { anyJobStatus: true }),
    [selection],
  )

  // The workspace's Stammdaten need the client record and its manager. Both
  // are fetched only while a mandate is in focus — the overall view has no
  // use for them, and the cockpit's rule is one failing call degrades one
  // panel, so each is settled to undefined rather than thrown.
  const company = (allCompanies ?? []).find((c) => c.id === mandate?.companyId)
  // Every contact at the client, so the mandate can show ITS OWN one and
  // offer the rest to choose from. It used to take `limit: 1` and render
  // whoever came back as "der Ansprechpartner", which named an arbitrary
  // colleague as the person who briefed the search.
  const { data: clientContacts } = useAsync(
    () =>
      mandate?.companyId
        ? api.managers({ companyId: mandate.companyId, limit: 200 }).catch(() => [])
        : Promise.resolve([]),
    [mandate?.companyId],
  )
  const manager = mandate?.managerId
    ? (clientContacts ?? []).find((m) => m.id === mandate.managerId)
    : undefined

  const newMandate = creating ? (
    <NewMandate
      onClose={() => setCreating(false)}
      onCreated={(jobId) => {
        setCreating(false)
        // Straight into the mandate just created — the next thing after
        // writing a search down is working it.
        onSelectMandate?.(jobId)
        reload()
      }}
    />
  ) : null

  const drawer = onSelectMandate ? (
    <MandateDrawer
      mandates={mandates}
      activeIds={selectedIds}
      onSelect={onSelectMandate}
      onCreate={() => setCreating(true)}
    />
  ) : null

  // Several mandates: the book of business, narrowed to the shortlist. The
  // sections below read the same data, so only `mandates` changes — there is
  // no second "filtered cockpit" to keep in step with this one.
  if (selection.length > 1) {
    const shortlist = {
      ...data,
      mandates: selection,
      processes: selection.flatMap((m) => m.cards),
    }
    return (
      <div className="flex gap-5 xl:gap-7">
        {newMandate}
      {drawer}
        <div className="mx-auto min-w-0 max-w-[1560px] flex-1 space-y-10 px-6">
          <header className="flex flex-wrap items-center gap-3">
            <h1 className="text-[32px] font-semibold leading-tight tracking-tight text-cockpit-text">
              {selection.length} {t('Mandate')}
            </h1>
            <span className="font-mono text-[12px] text-cockpit-faint">
              {selection.map((m) => m.title).join(' · ')}
            </span>
            <button
              type="button"
              onClick={() => onSelectMandate?.(null)}
              className="ml-auto font-mono text-[12px] text-cockpit-faint transition-colors hover:text-cockpit-text"
            >
              {t('Auswahl aufheben')}
            </button>
          </header>

          <ProcessSection
            mandates={runningInSelection}
            isLive={live.processes}
            unavailable={live.unavailable}
            loading={loading}
            onChanged={reload}
            onOpenMandate={onSelectMandate}
          />
          <NextActionsSection actions={shortlist.actions} />
        </div>
      </div>
    )
  }

  // A hash can name a mandate that no longer exists — a deleted job, or a
  // link from another workspace. That gets a sentence, not an empty screen.
  if (mandateId && !mandate) {
    return (
      <div className="flex gap-5 xl:gap-7">
        {newMandate}
      {drawer}
        <p className="mx-auto min-w-0 max-w-[1560px] flex-1 px-6 text-[15px] text-cockpit-dim">
          {t('Dieses Mandat gibt es in diesem Workspace nicht (mehr) — links eines auswählen.')}
        </p>
      </div>
    )
  }

  if (mandate) {
    return (
      <div className="flex gap-5 xl:gap-7">
        {newMandate}
      {drawer}
        <div className="mx-auto min-w-0 max-w-[1560px] flex-1 px-6">
          <MandateView
            mandate={mandate}
            company={company ?? undefined}
            manager={manager}
            managers={clientContacts ?? []}
            onBack={() => onSelectMandate?.(null)}
            onChanged={reload}
          />
        </div>
      </div>
    )
  }

  return (
    <div className="flex gap-5 xl:gap-7">
      {newMandate}
      {drawer}

      <div className="mx-auto min-w-0 max-w-[1560px] flex-1 space-y-10 px-6">
        <header id="section-signals" className="scroll-mt-24">
          <span className="font-mono text-[11px] uppercase tracking-[0.22em] text-mint-400">
            {t('Kommandozentrale')}
          </span>
          <h1 className="mt-1.5 text-[44px] font-semibold leading-tight tracking-tight text-cockpit-text">
            {t('Cockpit')}
          </h1>
          <p className="mt-2 max-w-xl text-[16px] leading-relaxed text-cockpit-dim">
            {t('Ein lebendiges System: es liest mit, hält jeden Prozess aktuell und erkennt, wo Umsatz entsteht.')}
          </p>
        </header>

        {/* The design's order, and it is an argument: what came in, what it is
            worth, where the work stands, what to do next — and only then the
            scoring, which is a view ON that work rather than part of it.
            ELI-44: the day's Wiedervorlagen come first — the recruiter's own
            to-dos, before anything the system noticed. */}
        <FollowUpsSection />
        {/* ELI-64: the tracking tiles this person chose. */}
        <CockpitTracking onOpenTracking={onGoToScreen ? () => onGoToScreen('tracking') : undefined} />
        <SignalsPanel signals={data.signals} />
        <RevenueSection slides={data.slides} closingIsLive={live.closing} />
        <ProcessSection
          mandates={running}
          isLive={live.processes}
          unavailable={live.unavailable}
          loading={loading}
          onChanged={reload}
          onOpenMandate={onSelectMandate}
        />
        <NextActionsSection actions={data.actions} />
        <JobScoringSection
          rows={data.jobScores}
          isLive={live.jobScores}
          unavailable={live.scoresUnavailable}
        />
        <CompetitionSection />
        <WorldStrip onGo={onGoToScreen} />
      </div>
    </div>
  )
}

/**
 * The design's compass, flattened into a strip: the work surfaces that sit
 * around the cockpit. The directions are the mock's own (→ Kandidatenwelt,
 * ← Business Development, ↑ Mandat & Kandidatensuche), kept so the two read
 * as one product even though this app routes by hash rather than by grid.
 */
function WorldStrip({ onGo }: { onGo?: (screen: ScreenKey) => void }) {
  if (!onGo) return null
  const WORLDS: { screen: ScreenKey; dir: string; label: string; dot: string }[] = [
    { screen: 'kandidaten', dir: '→', label: t('Kandidatenwelt'), dot: 'bg-coral-400' },
    { screen: 'markt', dir: '←', label: t('Business Development'), dot: 'bg-gold-400' },
    { screen: 'mandate', dir: '↑', label: t('Mandat & Kandidatensuche'), dot: 'bg-lav-400' },
  ]
  return (
    <div className="flex flex-wrap gap-2.5 border-t border-cockpit-line pt-5">
      {WORLDS.map((world) => (
        <button
          key={world.screen}
          type="button"
          onClick={() => onGo(world.screen)}
          className="flex items-center gap-2 rounded-lg border border-cockpit-line bg-cockpit-surface px-3.5 py-2.5 text-[12.5px] text-cockpit-text transition-all hover:-translate-y-0.5 hover:border-cockpit-edge"
        >
          <span className={cn('h-2.5 w-2.5 rounded-[3px]', world.dot)} />
          <span className="font-mono text-[12px] text-cockpit-faint">{world.dir}</span>
          {world.label}
        </button>
      ))}
    </div>
  )
}

