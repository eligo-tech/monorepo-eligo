// One running process, as a card: the ring, who on which mandate, the fee,
// and the nine-step stepper.
//
// Extracted from "03 Laufende Prozesse" so the per-job view can show the very
// same card. Two renderings of one process would drift, and a recruiter
// comparing the overall list with a mandate would have to work out which one
// to believe.
//
// It collapses. A mandate with five candidates is five summaries, five
// steppers and five assessments, and the question "who is on this mandate?"
// then needs a page of scrolling to answer. Collapsed, the card keeps the
// line that identifies it — name, role, mandate, fee — and adds the
// step it is on, so a folded card still says something.
//
// The choice is remembered per card, because a collapse that forgets itself
// on reload is a collapse nobody uses twice.
//
// ELI-84: in the overview ("Laufende Prozesse", `compact`) the card starts
// FOLDED, and folded it is one dense row — name, mandate, where the process
// stands ("Feedback ausstehend", "Interview am 14.12.2026"), the next date.
// The client asked for exactly that: the list was good, it was just tall.
// It keeps its own remembered key: `useRemembered` writes the default on
// first render, so every card anyone had seen already held "open" under the
// old key, and a new default under it would have changed nothing. The
// per-mandate view keeps the open card and its old key — there the card,
// with its assessment, IS the content.

import { t } from '@/i18n'

import type { ReactNode } from 'react'

import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react'

import { useRemembered } from '@/hooks/useRemembered'
import { nextDate, processStatus } from '../data/adapters'
import { ProgressRing } from './Gauge'
import { ProcessStepper } from './ProcessStepper'
import { Chip, Money, Panel } from './primitives'
import type { ProcessCard, ProcessStep } from '../data/types'

export function ProcessCardPanel({
  card,
  onStepClick,
  onAddStep,
  onRemoveStep,
  onMandateClick,
  summary,
  children,
  compact = false,
}: {
  card: ProcessCard
  /** The overview: folded to one row unless the recruiter opened it. */
  compact?: boolean
  onStepClick?: (step: ProcessStep) => void
  /** Only live cards can be edited: a demo card has no row to write to. */
  onAddStep?: (label: string, after: string | null) => Promise<void>
  onRemoveStep?: (step: ProcessStep) => Promise<void>
  /** Set in the overall view: the client name opens that mandate's view. */
  onMandateClick?: () => void
  /** Rendered between the title and the stepper — the summary, per mandate.
   *  Above the stepper on purpose: a recruiter opening a mandate asks who
   *  this is before they ask which step is next. The overall list leaves it
   *  out, where the question is the opposite one. */
  summary?: ReactNode
  /** Rendered inside the card, under the stepper — the assessment, per job. */
  children?: ReactNode
}) {
  const [collapsed, setCollapsed] = useRemembered(
    compact
      ? `eligo.processRow.${card.id}.collapsed`
      : `eligo.processCard.${card.id}.collapsed`,
    compact,
  )
  // Where the process stands — on the folded row and on the open card alike.
  const status = processStatus(card)
  const ended = card.steps.some((s) => s.state === 'out')
  const statusChip = <Chip tone={ended ? 'coral' : 'mint'}>{status}</Chip>
  const toggle = () => setCollapsed((shut) => !shut)

  const name = card.candidateId ? (
    <a
      href={`#kandidaten/${card.candidateId}`}
      title={t('{name} — Kandidatenakte öffnen', { name: card.candidateName })}
      className="underline decoration-cockpit-line decoration-1 underline-offset-[5px] transition-colors hover:text-mint-300 hover:decoration-mint-400"
    >
      {card.candidateName}
      <ExternalLink className="ml-1 inline h-3.5 w-3.5 align-[-1px] text-cockpit-faint" />
    </a>
  ) : (
    card.candidateName
  )
  const client = onMandateClick ? (
    <button
      type="button"
      onClick={onMandateClick}
      title={t('Mandat öffnen')}
      className="text-cockpit-dim underline-offset-2 transition-colors hover:text-cockpit-text hover:underline"
    >
      {card.client}
    </button>
  ) : (
    <>{card.client}</>
  )

  if (compact && collapsed) {
    const date = nextDate(card)
    return (
      <Panel tone="raised">
        {/* The whole row opens the card; the name and the client keep their
            own links, so a click on them is not also a toggle. The chevron
            is the keyboard's way in. */}
        <div
          onClick={(e) => {
            if ((e.target as HTMLElement).closest('a,button')) return
            toggle()
          }}
          className="flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2"
        >
          <button
            type="button"
            onClick={toggle}
            aria-expanded={false}
            title={t('Prozess ausklappen')}
            className="shrink-0 rounded-md border border-cockpit-line p-1 text-cockpit-faint transition-colors hover:border-cockpit-edge hover:text-cockpit-text"
          >
            <ChevronRight className="h-3.5 w-3.5" />
            <span className="sr-only">{t('Prozess ausklappen')}</span>
          </button>
          <span className="min-w-0 text-[14.5px] font-semibold text-cockpit-text">{name}</span>
          <span className="min-w-0 truncate font-mono text-[12px] text-cockpit-faint">
            {card.role} · {client}
          </span>
          <span className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
            {statusChip}
            {date && (
              <span className="font-mono text-[12px] text-cockpit-dim">{date}</span>
            )}
          </span>
        </div>
      </Panel>
    )
  }

  return (
    <Panel tone="raised" className="px-7 py-6">
      <div className="flex flex-wrap items-start gap-x-5 gap-y-3">
        <ProgressRing figure={card.progress} />

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-3">
            {/* The process says where the person stands; their record says
                who they are. The NAME is the way across — a bordered
                "Kandidatenakte" chip sat at the end of a long title and read
                as a tag, so the obvious thing to click was the only thing
                that did nothing. */}
            <h3 className="text-[19px] font-semibold text-cockpit-text">
              {name}
              <span className="text-cockpit-faint"> · </span>
              {card.role}
            </h3>
            {statusChip}
          </div>
          <p className="mt-1 font-mono text-[13px] text-cockpit-faint">
            {client} · {card.paceLabel}
            {card.pacePro === 'demo' && (
              <sup
                title={t('Demo-Wert — keine Verweilzeiten im Reporting')}
                className="cursor-help"
              >
                °
              </sup>
            )}
          </p>
        </div>

        <div className="shrink-0 text-right">
          {/* No Honorarmodell yet, so the fee is a demo zero. The design shows
              a real figure here; "€ 0" would read as a fee of nothing, which
              is a claim. An em dash says "not known" instead. */}
          {card.fee.value > 0 ? (
            <Money figure={card.fee} className="block text-[22px] text-mint-400" />
          ) : (
            <span
              className="block text-[22px] text-cockpit-faint"
              title={t('Kein Honorarmodell hinterlegt')}
            >
              —
            </span>
          )}
          <span className="font-mono text-[12px] text-cockpit-faint">{t('Fee-Potenzial')}</span>
        </div>

        <button
          type="button"
          onClick={toggle}
          aria-expanded={!collapsed}
          title={collapsed ? t('Prozess ausklappen') : t('Prozess einklappen')}
          className="-mr-1 shrink-0 self-start rounded-lg border border-cockpit-line p-1.5 text-cockpit-faint transition-colors hover:border-cockpit-edge hover:text-cockpit-text"
        >
          {collapsed ? (
            <ChevronRight className="h-4 w-4" />
          ) : (
            <ChevronDown className="h-4 w-4" />
          )}
          <span className="sr-only">
            {collapsed ? t('Prozess ausklappen') : t('Prozess einklappen')}
          </span>
        </button>
      </div>

      {!collapsed && (
        <>
          {summary}

          <div className="mt-6">
            <ProcessStepper
              steps={card.steps}
              onStepClick={onStepClick}
              onAddStep={onAddStep}
              onRemoveStep={onRemoveStep}
            />
          </div>

          {children}
        </>
      )}
    </Panel>
  )
}
