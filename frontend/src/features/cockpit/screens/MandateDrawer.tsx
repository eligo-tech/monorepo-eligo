// The mandate list, on the left, open or shut.
//
// It used to be a row of chips built from the running processes — dynamic,
// but only ever nine of seventy-six mandates, because a chip row cannot hold
// more and a mandate with nobody in process had no chip at all. That is the
// wrong way round: a search with no candidates yet is exactly the one you
// open.
//
// So: every mandate, searchable, the ones in process first because that is
// where today's work is. Collapsible, and it remembers — a panel that
// reopens itself on every page load is a panel you close twice.
//
// It is a RAIL, not a column: flush against the window's left edge, starting
// under the command bar, running to the bottom. It used to sit inside the
// centred 1560px container, which left a stripe of empty page to its left
// while 76 mandate titles were truncated inside 248 pixels — the width was
// being spent on the margin instead of on the names.

import { t } from '@/i18n'

import { useMemo, useState } from 'react'
import { PanelLeftClose, PanelLeftOpen, Plus, Search } from 'lucide-react'

import { cn } from '@/lib/cn'
import { useRemembered } from '@/hooks/useRemembered'
import { isActiveCard } from '../data/adapters'
import type { Mandate } from '../data/types'
import { isLive, jobStatusLabel } from '../ui/jobStatus'

const STORAGE_KEY = 'eligo.mandateDrawer.open'
/** ELI-83: whether finished mandates and Markt leads are listed too. */
const CLOSED_KEY = 'eligo.mandateDrawer.showClosed'

/** Processes still running on this mandate — rejected ones do not count. */
const activeCount = (mandate: Mandate) => mandate.cards.filter(isActiveCard).length

function matches(mandate: Mandate, query: string): boolean {
  if (!query) return true
  const haystack = `${mandate.title} ${mandate.client} ${mandate.ref}`.toLowerCase()
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((term) => haystack.includes(term))
}

function Row({
  mandate,
  active,
  onSelect,
}: {
  mandate: Mandate
  active: boolean
  onSelect: () => void
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={active ? 'true' : undefined}
      className={cn(
        'flex w-full items-baseline gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors',
        active
          ? 'bg-white/[0.07] text-cockpit-text'
          : 'text-cockpit-dim hover:bg-white/[0.03] hover:text-cockpit-text',
      )}
    >
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13px]">{mandate.title}</span>
        <span className="block truncate text-[11.5px] text-cockpit-faint">
          {mandate.client}
          {!isLive(mandate.status) && mandate.status ? ` · ${jobStatusLabel(mandate.status)}` : ''}
        </span>
      </span>
      {activeCount(mandate) > 0 && (
        <span className="shrink-0 font-mono text-[11px] text-mint-400">
          {activeCount(mandate)}
        </span>
      )}
    </button>
  )
}

export function MandateDrawer({
  mandates,
  activeIds,
  onSelect,
  onCreate,
}: {
  /** Every mandate in the workspace, in process or not. */
  mandates: Mandate[]
  /** What the cockpit is currently showing — one, several, or none. */
  activeIds: string[]
  onSelect: (id: string | null) => void
  /** Opens the "Neues Mandat" form. Absent where creating makes no sense. */
  onCreate?: () => void
}) {
  const [open, setOpen] = useRemembered(STORAGE_KEY, true)
  const [query, setQuery] = useState('')
  // ELI-83: active by default. Finished mandates and leads from Markt are one
  // click away, and the choice is remembered; a selected one always shows.
  const [showClosed, setShowClosed] = useRemembered(CLOSED_KEY, false)

  const { running, rest, closed, closedTotal } = useMemo(() => {
    const visible = mandates.filter((m) => matches(m, query))
    const live = visible.filter((m) => isLive(m.status))
    const notLive = visible.filter((m) => !isLive(m.status))
    return {
      running: live.filter((m) => activeCount(m) > 0),
      rest: live.filter((m) => activeCount(m) === 0),
      closed: showClosed ? notLive : notLive.filter((m) => activeIds.includes(m.id)),
      closedTotal: notLive.length,
    }
  }, [mandates, query, showClosed, activeIds])

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        title={t('Mandate einblenden')}
        className="sticky top-20 ml-0 flex h-fit shrink-0 items-center gap-2 rounded-r-lg border-y border-r border-cockpit-line py-3 pl-1.5 pr-2 font-mono text-[11px] uppercase tracking-[0.1em] text-cockpit-faint transition-colors hover:border-cockpit-edge hover:text-cockpit-text"
      >
        <PanelLeftOpen className="h-4 w-4" />
        <span className="[writing-mode:vertical-rl]">{t('Mandate')}</span>
      </button>
    )
  }

  return (
    <aside className="sticky top-20 flex h-[calc(100vh-6rem)] w-[270px] shrink-0 flex-col rounded-r-xl border-y border-r border-cockpit-line bg-cockpit-inset lg:w-[300px] xl:w-[340px]">
      <div className="flex items-center gap-2 border-b border-cockpit-line pl-4 pr-3 py-2">
        <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-cockpit-faint">
          {t('Mandate')}
        </span>
        <span className="font-mono text-[11px] text-cockpit-faint">
          {mandates.length}
        </span>
        {/* Second entry point for a new mandate: the drawer is where you
            look when the search you want is not in the list yet. */}
        {onCreate && (
          <button
            type="button"
            onClick={onCreate}
            title={t('Neues Mandat anlegen')}
            className="ml-auto flex items-center gap-1 font-mono text-[11px] text-mint-300 transition-colors hover:text-mint-200"
          >
            <Plus className="h-3.5 w-3.5" /> {t('Neu')}
          </button>
        )}
        <button
          type="button"
          onClick={() => setOpen(false)}
          title={t('Mandate ausblenden')}
          className={cn(
            'text-cockpit-faint transition-colors hover:text-cockpit-text',
            !onCreate && 'ml-auto',
          )}
        >
          <PanelLeftClose className="h-4 w-4" />
        </button>
      </div>

      <label className="flex items-center gap-2 border-b border-cockpit-line pl-4 pr-3 py-2">
        <Search className="h-3.5 w-3.5 shrink-0 text-cockpit-faint" />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('Mandat oder Firma…')}
          className="w-full bg-transparent text-[12.5px] text-cockpit-text placeholder:text-cockpit-faint focus:outline-none"
        />
      </label>

      <div className="min-h-0 flex-1 overflow-y-auto py-2 pl-2.5 pr-2">
        <button
          type="button"
          onClick={() => onSelect(null)}
          aria-current={activeIds.length === 0 ? 'true' : undefined}
          className={cn(
            'mb-1 w-full rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-colors',
            activeIds.length === 0
              ? 'bg-white/[0.07] text-cockpit-text'
              : 'text-cockpit-dim hover:bg-white/[0.03] hover:text-cockpit-text',
          )}
        >
          {t('Gesamt')}
          <span className="block text-[11.5px] text-cockpit-faint">
            {t('Alle laufenden Prozesse')}
          </span>
        </button>

        {running.length > 0 && (
          <>
            <p className="px-2.5 pb-1 pt-3 font-mono text-[10.5px] uppercase tracking-[0.1em] text-cockpit-faint">
              {t('Im Prozess')} · {running.length}
            </p>
            {running.map((mandate) => (
              <Row
                key={mandate.id}
                mandate={mandate}
                active={activeIds.includes(mandate.id)}
                onSelect={() => onSelect(mandate.id)}
              />
            ))}
          </>
        )}

        {rest.length > 0 && (
          <>
            <p className="px-2.5 pb-1 pt-3 font-mono text-[10.5px] uppercase tracking-[0.1em] text-cockpit-faint">
              {t('Ohne Prozess')} · {rest.length}
            </p>
            {rest.map((mandate) => (
              <Row
                key={mandate.id}
                mandate={mandate}
                active={activeIds.includes(mandate.id)}
                onSelect={() => onSelect(mandate.id)}
              />
            ))}
          </>
        )}

        {closed.length > 0 && (
          <>
            <p className="px-2.5 pb-1 pt-3 font-mono text-[10.5px] uppercase tracking-[0.1em] text-cockpit-faint">
              {t('Inaktiv & Leads')} · {closed.length}
            </p>
            {closed.map((mandate) => (
              <Row
                key={mandate.id}
                mandate={mandate}
                active={activeIds.includes(mandate.id)}
                onSelect={() => onSelect(mandate.id)}
              />
            ))}
          </>
        )}

        {closedTotal > 0 && (
          <button
            type="button"
            onClick={() => setShowClosed((v) => !v)}
            aria-pressed={showClosed}
            className="mt-2 w-full px-2.5 py-1.5 text-left font-mono text-[11px] text-cockpit-faint transition-colors hover:text-cockpit-text"
          >
            {showClosed
              ? t('Inaktive & Leads ausblenden')
              : t('Inaktive & Leads zeigen · {n}', { n: closedTotal })}
          </button>
        )}

        {running.length === 0 && rest.length === 0 && closed.length === 0 && query && (
          <p className="px-2.5 py-6 text-center text-[12.5px] text-cockpit-faint">
            {t('Kein Mandat passt zu „{query}“.', { query })}
          </p>
        )}
      </div>
    </aside>
  )
}
