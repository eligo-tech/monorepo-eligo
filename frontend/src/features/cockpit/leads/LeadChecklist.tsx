// The lead checklist (ELI-81): Kontaktanfrage · Anruf · E-Mail Vorstellung ·
// Profile gesendet · FollowUp — compact on the Leads row, full on the lead's
// page.
//
// A box is never stored as a box. The backend derives it from the notes and
// Wiedervorlagen (`managers/checklist.py`), so a call logged on the row ticks
// "Anruf" by itself. Ticking an open box by hand files ONE ordinary note of
// that kind, with the recruiter's name — the history shows it and Tracking
// counts it. A ticked box is not a button: it is backed by a real entry, and
// this list never deletes one. Hover says when and by whom. No order is
// enforced — "müssen/können".

import { useState } from 'react'
import { CheckSquare, Square } from 'lucide-react'

import { api } from '@/api/client'
import { actorLabel, useMemberNames } from '@/auth/memberNames'
import type { ChecklistStepDTO } from '@/api/types'
import { t } from '@/i18n'
import { dateTime } from '@/i18n/format'
import { cn } from '@/lib/cn'

export const CHECKLIST_STEPS = ['contact_request', 'call', 'intro_email', 'profiles_sent', 'follow_up'] as const

export function checklistLabel(key: string): string {
  switch (key) {
    case 'contact_request':
      return t('Kontaktanfrage')
    case 'call':
      return t('Anruf')
    case 'intro_email':
      return t('E-Mail Vorstellung')
    case 'profiles_sent':
      return t('Profile gesendet')
    case 'follow_up':
      return t('FollowUp')
    default:
      return key
  }
}

/** The hover text: who and when for a ticked box, what a click does for an open one.
 *  ELI-88: `by` may be a Clerk user id (no name in the session token) — it is
 *  named from the workspace's members, and a raw id is never shown. */
export function checklistTitle(step: ChecklistStepDTO, names: ReadonlyMap<string, string> = new Map()): string {
  if (!step.done) return t('Abhaken: wird als Notiz mit Ihrem Namen gespeichert')
  const when = step.at ? dateTime(step.at) : ''
  return [when, actorLabel(step.by, names) ?? t('unbekannt')].filter(Boolean).join(' · ')
}

export function LeadChecklist({
  managerId,
  steps,
  full = false,
  onChanged,
}: {
  managerId: string
  steps: ChecklistStepDTO[] | null | undefined
  /** The lead's page: a heading and the who/when written out. */
  full?: boolean
  /** The boxes after a tick — the server's answer, not a guess. */
  onChanged?: (steps: ChecklistStepDTO[]) => void
}) {
  const [busy, setBusy] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const names = useMemberNames()
  if (!steps || steps.length === 0) return null

  const tick = async (key: string) => {
    if (busy) return
    setBusy(key)
    setFailed(false)
    try {
      const r = await api.tickManagerChecklist(managerId, key)
      onChanged?.(r.steps)
    } catch {
      setFailed(true)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div
      className={cn('flex flex-wrap items-center gap-1.5', full ? 'gap-2' : '')}
      aria-label={t('Checkliste')}
    >
      {full && (
        <span className="mr-1 font-mono text-[11px] uppercase tracking-[0.12em] text-cockpit-faint">
          {t('Checkliste')}
        </span>
      )}
      {steps.map((step) => {
        const Icon = step.done ? CheckSquare : Square
        const body = (
          <>
            <Icon className={cn('h-3.5 w-3.5 shrink-0', step.done ? 'text-mint-400' : 'text-cockpit-faint')} />
            {checklistLabel(step.key)}
            {full && step.done && (
              <span className="text-[11px] text-cockpit-faint">· {checklistTitle(step, names)}</span>
            )}
          </>
        )
        const cls = cn(
          'flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[11px]',
          step.done ? 'border-mint-600/50 text-cockpit-text' : 'border-cockpit-line text-cockpit-dim',
        )
        return step.done ? (
          <span key={step.key} data-step={step.key} data-done="true" title={checklistTitle(step, names)} className={cls}>
            {body}
          </span>
        ) : (
          <button
            key={step.key}
            type="button"
            data-step={step.key}
            data-done="false"
            title={checklistTitle(step, names)}
            disabled={busy !== null}
            onClick={() => void tick(step.key)}
            className={cn(cls, 'transition-colors hover:border-cockpit-edge hover:text-mint-400')}
          >
            {body}
          </button>
        )
      })}
      {failed && <span className="text-[11px] text-coral-400">{t('Speichern fehlgeschlagen.')}</span>}
    </div>
  )
}
