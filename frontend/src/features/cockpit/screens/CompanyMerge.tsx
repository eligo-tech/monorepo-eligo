// ELI-79 on the company page: "Personalberatung" — Markt's name rule and this
// workspace's correction of it — and "Mit anderem Unternehmen zusammenführen"
// for a company held twice: pick the company to keep, see what moves, confirm;
// the duplicate is gone and the kept company opens.

import { t } from '@/i18n'

import { useEffect, useState } from 'react'
import { GitMerge, Search } from 'lucide-react'

import { api } from '@/api/client'
import type { CompanyAgencyDTO, CompanyMergePreviewDTO, CompanyOverviewRowDTO } from '@/api/types'
import { Button, FIELD } from '../ui/forms'
import { agencyView, mergeLines, mergeTargets } from '../ui/companyMerge'

export function AgencyLine({
  companyId,
  agency,
  onDone,
}: {
  companyId: string
  agency: CompanyAgencyDTO | null | undefined
  onDone: () => void
}) {
  const view = agencyView(agency)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const write = async (value: boolean | null) => {
    setBusy(true)
    setError(null)
    try {
      await api.setCompanyAgency(companyId, value)
      onDone()
    } catch {
      setError(t('Nicht gespeichert — bitte erneut versuchen.'))
    }
    setBusy(false)
  }

  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-[13px]">
      <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-cockpit-faint">
        {t('Personalberatung')}
      </span>
      <span className={view.isAgency ? 'text-gold-400' : 'text-cockpit-dim'}>
        {view.isAgency ? t('ja') : t('nein')}
      </span>
      <span className="text-cockpit-faint">
        {view.corrected ? t('· von Hand korrigiert') : t('· laut Markt (nach dem Firmennamen)')}
      </span>
      <button
        type="button"
        disabled={busy}
        onClick={() => void write(view.next)}
        className="text-cockpit-faint underline-offset-2 hover:text-cockpit-text hover:underline"
        title={t('Gilt nur in diesem Workspace — auch für „Personalberatungen ausblenden“ im Markt.')}
      >
        {view.next ? t('Ist eine Personalberatung') : t('Ist keine Personalberatung')}
      </button>
      {view.corrected && (
        <button
          type="button"
          disabled={busy}
          onClick={() => void write(null)}
          className="text-cockpit-faint underline-offset-2 hover:text-cockpit-text hover:underline"
        >
          {t('wieder wie im Markt')}
        </button>
      )}
      {error && <span className="text-coral-400">{error}</span>}
    </div>
  )
}

export function MergeCompany({
  companyId,
  companyName,
  onMerged,
}: {
  companyId: string
  companyName: string
  /** The kept company's id — open its page. */
  onMerged: (targetId: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<CompanyOverviewRowDTO[]>([])
  const [target, setTarget] = useState<CompanyOverviewRowDTO | null>(null)
  const [preview, setPreview] = useState<CompanyMergePreviewDTO | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open || target || q.trim().length < 2) {
      setHits([])
      return
    }
    let live = true
    const timer = setTimeout(() => {
      api
        .findCompanies(q.trim())
        .then((rows) => live && setHits(mergeTargets(rows, companyId).slice(0, 8)))
        .catch(() => live && setHits([]))
    }, 250)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [open, q, target, companyId])

  const pick = async (row: CompanyOverviewRowDTO) => {
    setTarget(row)
    setPreview(null)
    setError(null)
    try {
      setPreview(await api.companyMergePreview(companyId, row.id))
    } catch {
      setError(t('Vorschau konnte nicht geladen werden.'))
    }
  }

  const reset = () => {
    setOpen(false)
    setQ('')
    setTarget(null)
    setPreview(null)
    setError(null)
  }

  const confirm = async () => {
    if (!target) return
    setBusy(true)
    setError(null)
    try {
      await api.mergeCompany(companyId, target.id)
      onMerged(target.id)
    } catch {
      setError(t('Nicht zusammengeführt — bitte erneut versuchen.'))
      setBusy(false)
    }
  }

  if (!open)
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="mt-2 flex items-center gap-1 text-[13px] text-cockpit-faint underline-offset-2 hover:text-cockpit-text hover:underline"
        title={t('Für ein Unternehmen, das doppelt im System ist.')}
      >
        <GitMerge className="h-3.5 w-3.5" />
        {t('Mit anderem Unternehmen zusammenführen')}
      </button>
    )

  return (
    <div className="mt-3 space-y-2 rounded-md border border-cockpit-line p-3 text-[13px]">
      <p className="text-cockpit-dim">
        {t('„{name}“ wird in das gewählte Unternehmen übernommen und danach entfernt.', { name: companyName })}
      </p>
      {!target ? (
        <>
          <label className="flex items-center gap-2">
            <Search className="h-3.5 w-3.5 text-cockpit-faint" />
            <input
              className={FIELD}
              placeholder={t('Unternehmen suchen, das bleiben soll')}
              value={q}
              onChange={(e) => setQ(e.target.value)}
              autoFocus
            />
          </label>
          {hits.length > 0 && (
            <ul>
              {hits.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    onClick={() => void pick(row)}
                    className="flex w-full items-center gap-2 border-b border-cockpit-line/60 py-1.5 text-left last:border-0 hover:text-mint-400"
                  >
                    <span className="text-cockpit-text">{row.name}</span>
                    {row.location && <span className="text-cockpit-faint">{row.location}</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <div className="space-y-2">
          <p className="text-cockpit-text">
            {t('Bleibt: {name}', { name: target.name })}
            {target.location && <span className="text-cockpit-faint"> · {target.location}</span>}
          </p>
          {preview && (
            <>
              <ul className="list-disc pl-5 text-cockpit-dim">
                {mergeLines(preview).map((line) => (
                  <li key={line}>{line}</li>
                ))}
                {mergeLines(preview).length === 0 && <li>{t('Nichts zu übernehmen.')}</li>}
              </ul>
              {preview.same_names.length > 0 && (
                <p className="text-gold-400">
                  {t('Bei beiden Unternehmen: {names} — bitte danach prüfen, ob es dieselbe Person ist.', {
                    names: preview.same_names.join(', '),
                  })}
                </p>
              )}
            </>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {target && (
          <Button tone="primary" disabled={busy || !preview} onClick={() => void confirm()}>
            {t('Zusammenführen')}
          </Button>
        )}
        {target && (
          <Button onClick={() => { setTarget(null); setPreview(null) }}>{t('Anderes wählen')}</Button>
        )}
        <Button onClick={reset}>{t('Abbrechen')}</Button>
        {error && <span className="text-coral-400">{error}</span>}
      </div>
    </div>
  )
}
