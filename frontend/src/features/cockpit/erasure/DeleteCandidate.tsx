// ELI-72: "Löschen" on a candidate — the bottom of the candidate's page.
//
// To the user it IS deleting: the candidate is gone from Eligo at once (the
// server archives and every list leaves them out) and the daily job erases
// the record within 180 days. One action, one dialog. When the person asked
// to be deleted (GDPR Art. 17), the checkbox hands over to the existing
// erasure dialog — name to confirm, reason, date, confirmation mail —
// unchanged. Admins only (ELI-27); the server's 403 is the control.

import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { ShieldAlert, Trash2 } from 'lucide-react'

import { api } from '@/api/client'
import { t } from '@/i18n'

import { isAdmin, useMe } from '../useMe'
import { EraseDialog } from './EraseSection'
import { describeEraseError } from './erasureView'

export function DeleteCandidateSection({
  id,
  name,
  email,
  onDeleted,
  open,
  onOpenChange,
  art17,
}: {
  id: string
  name: string
  email?: string | null
  /** The candidate is gone: close the page, reload the list. */
  onDeleted: () => void
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Opened from the note composer's "Löschen (DSGVO)": the box starts ticked. */
  art17?: boolean
}) {
  const me = useMe()
  if (!isAdmin(me)) return null
  return (
    <section className="mt-10 border-t border-cockpit-line pt-5">
      <p className="font-mono text-[11px] uppercase tracking-[0.12em] text-cockpit-faint">{t('Datenschutz')}</p>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-prose text-[13px] text-cockpit-dim">
          {t('Entfernt den Kandidaten aus Eligo; endgültig gelöscht wird er spätestens nach 6 Monaten.')}
        </p>
        <button
          type="button"
          onClick={() => onOpenChange(true)}
          className="flex items-center gap-1.5 rounded-md border border-coral-600 px-3 py-1.5 text-[13px] text-coral-300 hover:bg-coral-800"
        >
          <Trash2 className="h-4 w-4" />
          {t('Löschen')}
        </button>
      </div>
      {open && (
        <DeleteDialog
          id={id}
          name={name}
          email={email}
          art17={!!art17}
          onClose={() => onOpenChange(false)}
          onDeleted={onDeleted}
        />
      )}
    </section>
  )
}

function DeleteDialog({
  id,
  name,
  email,
  art17,
  onClose,
  onDeleted,
}: {
  id: string
  name: string
  email?: string | null
  art17: boolean
  onClose: () => void
  onDeleted: () => void
}) {
  const [requested, setRequested] = useState(art17)
  const [eraseNow, setEraseNow] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (eraseNow) return // the erasure dialog handles its own Escape
    // Capture phase, and stopped: Escape must not also close the drawer.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      e.stopPropagation()
      if (!busy) onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  })

  if (eraseNow) {
    return <EraseDialog subject="candidate" id={id} name={name} email={email} onClose={onClose} onErased={onDeleted} />
  }

  const submit = async () => {
    if (requested) {
      setEraseNow(true)
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.archiveCandidate(id)
      onDeleted()
    } catch (e) {
      setError(describeEraseError(e))
      setBusy(false)
    }
  }

  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 px-4" onClick={() => !busy && onClose()}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-candidate-title"
        className="w-full max-w-lg rounded-lg border border-coral-600 bg-cockpit-bg p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <p id="delete-candidate-title" className="flex items-center gap-2 text-[15px] text-coral-300">
          <ShieldAlert className="h-5 w-5" />
          {t('Kandidat löschen?')}
        </p>
        <div className="mt-3 space-y-4 text-[13.5px] text-cockpit-dim">
          <p>
            {t(
              '{name} wird aus Eligo entfernt und spätestens nach 6 Monaten endgültig gelöscht – mit Unterlagen, Notizen und Prozessen.',
              { name },
            )}
          </p>
          <label className="flex items-start gap-2">
            <input type="checkbox" checked={requested} onChange={(e) => setRequested(e.target.checked)} className="mt-1" />
            <span>{t('Die Person hat die Löschung verlangt – sofort endgültig löschen (DSGVO Art. 17)')}</span>
          </label>
          {error && (
            <p role="alert" className="text-coral-300">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              className="rounded-md border border-cockpit-line px-3 py-1.5 text-[13px] text-cockpit-text hover:bg-cockpit-surface"
            >
              {t('Abbrechen')}
            </button>
            <button
              type="button"
              autoFocus
              onClick={submit}
              disabled={busy}
              className="rounded-md border border-coral-600 bg-coral-800 px-3 py-1.5 text-[13px] text-coral-300 enabled:hover:bg-coral-600/40 disabled:opacity-40"
            >
              {busy ? t('Lösche …') : requested ? t('Weiter') : t('Löschen')}
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  )
}
