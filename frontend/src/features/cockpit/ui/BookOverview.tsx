// "Überblick": every mandate, and beside it the people running on it.
//
// This was a graph — root → Mandat → Kandidat, hand-drawn in SVG. Each mandate
// took a 72px box, the right half stayed empty until one was clicked, and a
// clicked one pushed its people onto rows below itself. ELI-84: too tall, and
// the status was not on it. SVG text also cannot wrap, so titles were cut.
//
// What it keeps from the graph: the ranking (best fit first, unassessed last),
// the fit colours, and the rule that nothing is invented — a candidate nobody
// has assessed reads "—", not a guess.
//
// The status is `processStatus`, the same sentence the list below shows. Two
// renderings of one process must not be able to disagree.

import { t } from '@/i18n'

import { useState } from 'react'

import { cn } from '@/lib/cn'
import { processStatus } from '../data/adapters'
import type { Mandate, ProcessCard } from '../data/types'
import { toneOf, type Tone } from './MandateGraph'

/** How many people a mandate shows before "+ n weitere". */
const SHOWN = 3

const EDGE: Record<Tone, string> = {
  mint: 'border-mint-500',
  gold: 'border-gold-500',
  coral: 'border-coral-500',
  none: 'border-cockpit-line',
}

const SCORE: Record<Tone, string> = {
  mint: 'text-mint-300',
  gold: 'text-gold-300',
  coral: 'text-coral-300',
  none: 'text-cockpit-faint',
}

/** No score sorts below every score, including 0 — and is still not a score. */
const fitOf = (card: ProcessCard): number => card.assessment?.fitScore ?? -1

/** Best fit first; people nobody has assessed last. */
export function byFit(cards: ProcessCard[]): ProcessCard[] {
  return [...cards].sort((a, b) => fitOf(b) - fitOf(a))
}

/** Mandates with a fitting candidate first; among the unassessed, the one with
 *  the most people waiting. */
export function rankMandates(mandates: Mandate[]): Mandate[] {
  const best = (m: Mandate) => Math.max(-1, ...m.cards.map(fitOf))
  return [...mandates].sort((a, b) => best(b) - best(a) || b.cards.length - a.cards.length)
}

function CandidateLine({ card }: { card: ProcessCard }) {
  const tone = toneOf(card)
  const fit = card.assessment?.fitScore
  const ended = card.steps.some((s) => s.state === 'out')
  return (
    <li className={cn('flex items-baseline gap-x-3 border-l-2 py-1 pl-3 leading-5', EDGE[tone])}>
      <span className="w-2/5 min-w-0 shrink-0 text-[13.5px] font-semibold text-cockpit-text">
        {card.candidateId ? (
          <a
            href={`#kandidaten/${card.candidateId}`}
            title={t('{name} — Kandidatenakte öffnen', { name: card.candidateName })}
            className="underline-offset-4 hover:text-mint-300 hover:underline"
          >
            {card.candidateName}
          </a>
        ) : (
          card.candidateName
        )}
      </span>
      <span className={cn('min-w-0 flex-1 text-[12.5px]', ended ? 'text-coral-300' : 'text-cockpit-dim')}>
        {processStatus(card)}
      </span>
      <span className={cn('shrink-0 font-mono text-[13px] font-semibold', SCORE[tone])}>
        {fit == null ? (
          <>
            <span aria-hidden>—</span>
            <span className="sr-only">{t('nicht bewertet')}</span>
          </>
        ) : (
          `${fit}/10`
        )}
      </span>
    </li>
  )
}

function MandateRow({ mandate, onOpen }: { mandate: Mandate; onOpen?: () => void }) {
  const [all, setAll] = useState(false)
  const cards = byFit(mandate.cards)
  const more = cards.length - SHOWN
  return (
    <li className="grid gap-x-6 gap-y-1 py-1 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 py-1">
        {onOpen ? (
          <button
            type="button"
            onClick={onOpen}
            title={t('Mandat öffnen')}
            className="max-w-full break-words text-left text-[13.5px] font-semibold leading-5 text-cockpit-text underline-offset-4 hover:text-mint-300 hover:underline"
          >
            {mandate.title}
          </button>
        ) : (
          <span className="min-w-0 break-words text-[13.5px] font-semibold leading-5 text-cockpit-text">
            {mandate.title}
          </span>
        )}
        <span className="min-w-0 break-words text-[12px] leading-5 text-cockpit-faint">{mandate.client}</span>
      </div>
      <div className="min-w-0">
        <ul>
          {(all ? cards : cards.slice(0, SHOWN)).map((card) => (
            <CandidateLine key={card.id} card={card} />
          ))}
        </ul>
        {more > 0 && (
          <button
            type="button"
            onClick={() => setAll((shown) => !shown)}
            aria-expanded={all}
            className="py-1 pl-3.5 text-[12px] text-cockpit-dim underline-offset-4 hover:text-cockpit-text hover:underline"
          >
            {all ? t('Weniger anzeigen') : t('+ {n} weitere', { n: String(more) })}
          </button>
        )}
      </div>
    </li>
  )
}

export function BookOverview({
  mandates,
  onOpenMandate,
}: {
  mandates: Mandate[]
  /** Opens the per-job view. */
  onOpenMandate?: (mandateId: string) => void
}) {
  return (
    <ul className="divide-y divide-cockpit-line">
      {rankMandates(mandates).map((mandate) => (
        <MandateRow
          key={mandate.id}
          mandate={mandate}
          onOpen={onOpenMandate && (() => onOpenMandate(mandate.id))}
        />
      ))}
    </ul>
  )
}
