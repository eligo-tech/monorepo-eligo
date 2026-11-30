// Upload a PDF CV → extract fields (preview, writes nothing) → save as a candidate.
//
// The preview step IS the verification gate: fields below the confidence threshold
// are marked and withheld, and the laufwise trace at the bottom shows each check as
// a predicate over the real extraction result rather than model prose.

import { t } from '@/i18n'

import { useRef, useState } from 'react'
import { AlertTriangle, Check, FileText, Loader2, UploadCloud } from 'lucide-react'
import { api } from '@/api/client'
import { rateLimitMessage } from '@/api/rateLimit'
import { ReaddDeclined, askReadd, withReaddConfirm } from '../../erasure/readd'
import type { CVExtractionResultDTO } from '@/api/types'
import { cn } from '@/lib/cn'
import { Button, CloseButton, Modal, SelectInput } from '../../ui/forms'
import { NEW_CANDIDATE_WORK_PERMIT, WORK_PERMITS } from './workPermit'

interface Props {
  onClose: () => void
  /** The new candidate's id (null when the server named none). */
  onCreated: (candidateId: string | null) => void
  /** ELI-82: uploaded on a mandate — the new candidate is assigned to it. */
  jobId?: string
}

/** What saving did: the candidate it created and, on a mandate, whether the
 *  assignment landed. `assigned` is null when there was nothing to assign. */
export interface CvSaveOutcome {
  candidateId: string | null
  assigned: boolean | null
}

/**
 * Save the candidate, then — when uploaded on a mandate — assign them to it.
 *
 * Two writes, so two failures. A failed save throws (nothing was created).
 * A failed assignment does NOT throw: the candidate exists by then, and
 * hiding that behind a generic error invites a second upload and a
 * duplicate. The caller says "angelegt, Zuordnung fehlgeschlagen" instead.
 * The assignment is idempotent per (candidate, mandate), so retrying it
 * through "Kandidat zuordnen" is safe.
 */
export async function saveAndAssign(
  save: () => Promise<Pick<CVExtractionResultDTO, 'candidate_id'>>,
  assign: (candidateId: string, jobId: string) => Promise<unknown>,
  jobId?: string,
): Promise<CvSaveOutcome> {
  const saved = await save()
  const candidateId = saved.candidate_id ?? null
  if (!jobId) return { candidateId, assigned: null }
  if (!candidateId) return { candidateId, assigned: false }
  try {
    await assign(candidateId, jobId)
    return { candidateId, assigned: true }
  } catch {
    return { candidateId, assigned: false }
  }
}

function ConfidenceBar({ value, review }: { value: number; review: boolean }) {
  const pct = Math.round(value * 100)
  const tone = review ? 'bg-gold-400' : value >= 0.85 ? 'bg-mint-400' : 'bg-mint-600'
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-[#26281f]">
        <div className={cn('h-full rounded-full', tone)} style={{ width: `${pct}%` }} />
      </div>
      <span className="w-9 font-mono text-[12px] text-cockpit-faint">{pct}%</span>
    </div>
  )
}

export function CvUploadModal({ onClose, onCreated, jobId }: Props) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [result, setResult] = useState<CVExtractionResultDTO | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [workPermit, setWorkPermit] = useState(NEW_CANDIDATE_WORK_PERMIT)
  // Saved, but the assignment to the mandate failed: saving again would
  // create the same person twice, so the button stays off.
  const [created, setCreated] = useState(false)

  async function handleFile(f: File) {
    setFile(f)
    setError(null)
    setResult(null)
    setLoading(true)
    try {
      setResult(await api.extractCv(f, false)) // preview — writes nothing
    } catch (e) {
      setError(rateLimitMessage(e) ?? ((e as Error).message || 'Extraktion fehlgeschlagen'))
    } finally {
      setLoading(false)
    }
  }

  async function handleSave() {
    if (!file) return
    setSaving(true)
    setError(null)
    try {
      // The preview already knows when the address belongs to someone erased
      // here: ask BEFORE saving, so the (paid) extraction is not re-run by a
      // refused save. The wrapper still covers a preview that could not tell.
      let override = false
      if (result?.suppressed_on) {
        override = await askReadd(result.suppressed_on)
        if (!override) throw new ReaddDeclined()
      }
      const outcome = await saveAndAssign(
        () => withReaddConfirm((o) => api.extractCv(file, true, override || o, workPermit)),
        api.assignToJob,
        jobId,
      )
      onCreated(outcome.candidateId)
      if (outcome.assigned === false) {
        setCreated(true)
        setSaving(false)
        setError(
          t('Kandidat angelegt, Zuordnung fehlgeschlagen — bitte über „Kandidat zuordnen“ nachholen.'),
        )
        return
      }
      onClose()
    } catch (e) {
      setError(rateLimitMessage(e) ?? ((e as Error).message || t('Speichern fehlgeschlagen')))
      setSaving(false)
    }
  }

  const accepted = result?.fields.filter((f) => !f.needs_review).length ?? 0
  const scanned = result !== null && result.text_chars === 0

  return (
    <Modal onClose={onClose} className="max-w-3xl">
      {/* Header */}
      <div className="flex items-start justify-between gap-4 border-b border-cockpit-line px-6 py-4">
        <div>
          <h2 className="text-[19px] font-semibold tracking-tight text-cockpit-text">
            {t('Kandidat aus CV')}
          </h2>
          <p className="mt-0.5 text-[13px] text-cockpit-dim">
            {t('PDF hochladen — Felder werden extrahiert und geprüft.')}
            {jobId && ` ${t('Der Kandidat wird diesem Mandat zugeordnet.')}`}
          </p>
        </div>
        <CloseButton onClose={onClose} />
      </div>

      <div className="flex-1 overflow-y-auto px-6 py-5">
        {/* Dropzone */}
        {!result && (
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragging(false)
              const f = e.dataTransfer.files?.[0]
              if (f) handleFile(f)
            }}
            className={cn(
              'flex w-full flex-col items-center gap-3 rounded-2xl border-2 border-dashed px-6 py-14 transition-colors',
              dragging
                ? 'border-mint-500 bg-mint-800/20'
                : 'border-cockpit-line hover:border-cockpit-edge hover:bg-white/[0.02]',
            )}
          >
            {loading ? (
              <Loader2 className="h-8 w-8 animate-spin text-mint-400" />
            ) : (
              <UploadCloud className="h-8 w-8 text-mint-400" />
            )}
            <div className="text-center">
              <div className="font-semibold text-cockpit-text">
                {loading ? t('Wird extrahiert…') : t('PDF hierher ziehen oder klicken')}
              </div>
              <div className="mt-0.5 font-mono text-[12px] text-cockpit-faint">
                {t('Nur PDF · max. 10 MB')}
              </div>
            </div>
          </button>
        )}

        <input
          ref={inputRef}
          type="file"
          accept="application/pdf"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) handleFile(f)
          }}
        />

        {error && (
          <div className="mt-4 rounded-xl border border-coral-600 bg-coral-800/25 px-4 py-3 text-[14px] text-coral-300">
            {error}
          </div>
        )}

        {/* Results */}
        {result && (
          <div>
            <div className="flex flex-wrap items-center gap-2 text-[14px] text-cockpit-dim">
              <FileText className="h-4 w-4 shrink-0 text-cockpit-faint" />
              <span className="font-medium text-cockpit-text">{result.document_name}</span>
              <span className="font-mono text-[13px] text-cockpit-faint">
                · {t('{n} von {total} Feldern übernommen', { n: accepted, total: result.fields.length })}
              </span>
            </div>

            {scanned && (
              <div className="mt-3 flex items-center gap-2 rounded-xl border border-gold-600 bg-gold-800/25 px-4 py-3 text-[13px] text-gold-300">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                {t('Kein Text erkannt — vermutlich ein gescanntes/Bild-PDF. OCR nötig.')}
              </div>
            )}

            <div className="mt-4 divide-y divide-cockpit-line rounded-2xl border border-cockpit-line">
              {result.fields.map((f) => (
                <div key={f.field} className="flex flex-wrap items-center gap-4 px-4 py-3">
                  <div className="w-32 shrink-0 font-mono text-[12px] uppercase tracking-[0.08em] text-cockpit-faint">
                    {f.label}
                  </div>
                  <div className="min-w-0 flex-1 truncate text-[14px] font-medium text-cockpit-text">
                    {f.value}
                  </div>
                  <ConfidenceBar value={f.confidence} review={f.needs_review} />
                  {f.needs_review ? (
                    <span className="flex w-28 items-center gap-1 font-mono text-[12px] text-gold-400">
                      <AlertTriangle className="h-3.5 w-3.5" /> {t('Prüfen')}
                    </span>
                  ) : (
                    <span className="flex w-28 items-center gap-1 font-mono text-[12px] text-mint-400">
                      <Check className="h-3.5 w-3.5" /> {t('Übernommen')}
                    </span>
                  )}
                </div>
              ))}
              {result.fields.length === 0 && (
                <div className="px-4 py-6 text-center text-[14px] text-cockpit-dim">
                  {t('Keine Felder erkannt.')}
                </div>
              )}
            </div>

            <p className="mt-3 text-[12px] leading-relaxed text-cockpit-faint">
              {t('Felder unter der Konfidenzschwelle werden markiert und nicht automatisch übernommen — sie gehen in die manuelle Prüfung.')}
            </p>

            {/* laufwise verification trace — every check is a predicate over real
                state (the extracted result / the DB), not model text. */}
            {result.notes.length > 0 && (
              <details className="mt-4 rounded-2xl border border-cockpit-line">
                <summary className="cursor-pointer px-4 py-2.5 text-[13px] font-semibold text-cockpit-text">
                  {t('Prüf-Protokoll')}{' '}
                  <span className="font-mono font-normal text-cockpit-faint">
                    (laufwise · {result.notes.length})
                  </span>
                </summary>
                <div className="space-y-1 border-t border-cockpit-line px-4 py-3 font-mono text-[12px] leading-relaxed">
                  {result.notes.map((n, i) => (
                    <div
                      key={i}
                      className={cn(
                        'flex gap-1.5',
                        n.startsWith('✗') ? 'text-coral-400' : 'text-cockpit-dim',
                      )}
                    >
                      {n}
                    </div>
                  ))}
                </div>
              </details>
            )}
          </div>
        )}

        {/* ELI-28: a CV says nothing about the right to work, so it is the
            recruiter's call, preselected as Staatsbürger. */}
        {result && (
          <div className="mt-5 max-w-xs">
            <SelectInput
              label={t('Arbeitserlaubnis')}
              value={workPermit}
              onChange={setWorkPermit}
              options={WORK_PERMITS}
            />
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between gap-3 border-t border-cockpit-line px-6 py-4">
        <button
          type="button"
          onClick={() => {
            setResult(null)
            setFile(null)
            setError(null)
          }}
          className={cn(
            'font-mono text-[13px] text-cockpit-faint transition-colors hover:text-cockpit-text',
            (!result || created) && 'invisible',
          )}
        >
          {t('Andere Datei')}
        </button>
        <div className="flex items-center gap-3">
          <Button onClick={onClose}>{created ? t('Schließen') : t('Abbrechen')}</Button>
          <Button
            tone="primary"
            onClick={handleSave}
            disabled={!result || saving || created || result.fields.length === 0}
          >
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            {t('Als Kandidat speichern')}
          </Button>
        </div>
      </div>
    </Modal>
  )
}
