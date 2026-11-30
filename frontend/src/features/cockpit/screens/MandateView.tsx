// The cockpit, scoped to one mandate.
//
// The overall view answers "where does the book of business stand". This one
// answers the question a client actually asks on the phone: *where does MY
// search stand* — who is in it, how far each has come, and how they measure
// against the Suchprofil. The flat list of process cards could only be read
// sideways to answer that.
//
// Both halves of a mandate are on the page: what is being searched for (the
// Suchprofil, from the job record) and who is running on it (the same process
// cards as the overall view, plus each candidate's Kandidatenauswertung).

import { t } from '@/i18n'

import { useState } from 'react'
import { ArrowLeft, UploadCloud } from 'lucide-react'

import { AssessmentEditor } from '../ui/AssessmentEditor'
import { AssessmentPanel } from '../ui/AssessmentPanel'
import { CandidateSummary } from '../ui/CandidateSummary'
import { MandateGraph, MandateGraphLegend } from '../ui/MandateGraph'
import { HistoryTrail } from '../ui/HistoryTrail'
import { api } from '@/api/client'
import { ProcessCardPanel } from '../ui/ProcessCardPanel'
import { StepEditor } from '../ui/StepEditor'
import { Panel, SectionHeader } from '../ui/primitives'
import { useRemembered } from '@/hooks/useRemembered'
import { isAdmin, useMe } from '../useMe'
import type { CompanyDTO, ManagerDTO } from '@/api/types'
import { ActivityPanel } from './mandate/ActivityPanel'
import { FeedbackPanel } from './mandate/FeedbackPanel'
import { LinkedInSearchPanel } from './mandate/LinkedInSearchPanel'
import { StammdatenPanel } from './mandate/StammdatenPanel'
import { AssignCandidate } from './mandate/AssignCandidate'
import { CvUploadModal } from './kandidaten/CvUploadModal'
import { PanelHead } from './mandate/parts'
import { BriefingPanel } from './mandate/BriefingPanel'
import { KiBewertung } from './mandate/KiBewertung'
import { SuchprofilPanel } from './mandate/SuchprofilPanel'
import type { Mandate, ProcessCard, ProcessStep } from '../data/types'

/** The money, measured against the band — arithmetic, not an opinion.
 *
 *  "Verhandelbar" is its own state and is deliberately not red: a wish above
 *  the band with a floor inside it is the conversation the recruiter is paid
 *  to have, and colouring it like a rejection would lose the candidate the
 *  example document scores 8/10. */
function SalaryVerdict({ fit }: { fit: NonNullable<ProcessCard['salaryFit']> }) {
  const TONE = {
    fits: 'border-mint-600 bg-mint-800/30 text-mint-300',
    negotiable: 'border-gold-600 bg-gold-800/30 text-gold-300',
    above_band: 'border-coral-600 bg-coral-800/30 text-coral-300',
  } as const
  const LABEL = {
    fits: t('Gehalt im Band'),
    negotiable: t('Gehalt verhandelbar'),
    above_band: t('Gehalt über Band'),
  } as const

  return (
    <div className="mt-5 flex flex-wrap items-center gap-2.5">
      <span
        className={`rounded-md border px-2 py-0.5 font-mono text-[12px] leading-5 ${TONE[fit.status]}`}
      >
        {LABEL[fit.status]}
      </span>
      {fit.detail && (
        <span className="font-mono text-[12px] text-cockpit-faint">{fit.detail}</span>
      )}
    </div>
  )
}

export function MandateView({
  mandate,
  company,
  manager,
  managers,
  onBack,
  onChanged,
}: {
  mandate: Mandate
  /** The client company record, for the Stammdaten block. */
  company?: CompanyDTO
  /** The mandate's OWN Ansprechpartner, when one has been named. */
  manager?: ManagerDTO
  /** Everyone at the client, to pick a contact from. */
  managers?: ManagerDTO[]
  onBack: () => void
  /** Re-read the cockpit after a step was written. */
  onChanged?: () => void
}) {
  const admin = isAdmin(useMe())
  // Which process is having its Kandidatenauswertung written right now.
  const [assessing, setAssessing] = useState<string | null>(null)
  const [graphShut, setGraphShut] = useRemembered(
    'eligo.panel.mandateGraph.collapsed',
    false,
  )
  const [editing, setEditing] = useState<{ card: ProcessCard; step: ProcessStep } | null>(
    null,
  )
  // ELI-82: a new person straight onto this mandate, from their CV.
  const [uploading, setUploading] = useState(false)
  const assessed = mandate.cards.filter((c) => c.assessment).length

  return (
    <div className="space-y-6">
      <header id="section-mandat" className="scroll-mt-24">
        <button
          type="button"
          onClick={onBack}
          className="flex items-center gap-1.5 font-mono text-[12px] uppercase tracking-[0.08em] text-cockpit-faint transition-colors hover:text-cockpit-text"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          {t('Gesamtansicht')}
        </button>
        <span className="mt-3 block font-mono text-[11px] uppercase tracking-[0.22em] text-lav-400">
          {t('Job-Workspace')}
        </span>
        <h1 className="mt-1.5 text-[40px] font-semibold leading-tight tracking-tight text-cockpit-text">
          {t('Mandat & Kandidatensuche')}
        </h1>
        <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-cockpit-dim">
          {t('Die Stammdaten des Mandats plus die komplette Kandidatensuche in einem Bereich — vom Job über Ansprache bis zu den Ergebnissen.')}
        </p>
        <p className="mt-3 font-mono text-[13px] text-cockpit-faint">
          {mandate.client} · {mandate.cards.length}{' '}
          {mandate.cards.length === 1 ? t('Kandidat') : t('Kandidaten')} {t('im Prozess')}
          {assessed > 0 && ` · ${t('{n} bewertet', { n: assessed })}`}
        </p>
      </header>

      {/* The anchor "Ansprechpartner fehlt" scrolls to (ELI-47). */}
      <div id="section-stammdaten" className="scroll-mt-24">
        <StammdatenPanel
          mandate={mandate}
          company={company}
          manager={manager}
          managers={managers}
          onChanged={onChanged}
        />
      </div>

      {/* What the client asked for, before what the candidates answered. */}
      <BriefingPanel mandate={mandate} managers={managers ?? []} onChanged={onChanged} />

      <FeedbackPanel mandate={mandate} onChanged={onChanged} />

      <section className="space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1">
            <SectionHeader
              id="section-prozesse"
              title={`${t('Laufende Prozesse')} · ${mandate.title}`}
              tone="coral"
              hint={t('Schritte antippen · Bewertung je Mandat')}
            />
          </div>
          {/* Both directions are real work: after a Gespräch you are on the
              person and think of mandates; working a mandate you are on the
              search and think of people. Only having the first meant filling
              a mandate required leaving it. */}
          {mandate.jobId && (
            <AssignCandidate
              jobId={mandate.jobId}
              role={mandate.title}
              assignedCandidateIds={mandate.cards
                .map((c) => c.candidateId)
                .filter((id): id is string => Boolean(id))}
              onAssigned={() => onChanged?.()}
            />
          )}
          {/* ELI-82: "Bei Mandat kann man noch keine Kandidaten hochladen" —
              upload, save and assign in one go, instead of Kandidaten first
              and "Kandidat zuordnen" after. */}
          {mandate.jobId && (
            <button
              type="button"
              onClick={() => setUploading(true)}
              className="flex items-center gap-1.5 rounded-lg border border-cockpit-line px-2.5 py-1.5 font-mono text-[12px] text-cockpit-dim transition-colors hover:border-cockpit-edge hover:text-mint-300"
            >
              <UploadCloud className="h-3.5 w-3.5" /> {t('CV hochladen')}
            </button>
          )}
        </div>
        {uploading && mandate.jobId && (
          <CvUploadModal
            jobId={mandate.jobId}
            onClose={() => setUploading(false)}
            onCreated={() => onChanged?.()}
          />
        )}
        {/* The shape of the mandate before its detail: one root, one child
            per candidate, best fit at the top. The cards below say more —
            but they say it in a column a screen and a half long, and "who is
            on this and which of them fits" is one glance. */}
        {mandate.cards.length > 0 && (
          <Panel className="mb-4 px-6 py-5">
            <PanelHead
              tag={t('Überblick')}
              tone="mint"
              title={t('Mandat und seine Kandidaten')}
              note={`${mandate.cards.length} ${
                mandate.cards.length === 1 ? t('Kandidat') : t('Kandidaten')
              } · ${t('nach Passung')}`}
              collapsed={graphShut}
              onToggle={() => setGraphShut((shut) => !shut)}
            />
            {graphShut ? null : (
              <>
                <MandateGraph mandate={mandate} />
                <MandateGraphLegend />
              </>
            )}
          </Panel>
        )}

        <div className="space-y-4">
          {mandate.cards.length === 0 ? (
            <Panel className="px-6 py-8 text-center text-[14px] text-cockpit-dim">
              {t('Noch niemand auf diesem Mandat — „Kandidat zuordnen" setzt den ersten Prozess auf.')}
            </Panel>
          ) : (
            mandate.cards.map((card) => (
              <ProcessCardPanel
                key={card.id}
                card={card}
                onStepClick={
                  card.editable ? (step) => setEditing({ card, step }) : undefined
                }
                onAddStep={
                  card.editable
                    ? async (label, after) => {
                        await api.addProcessStep(card.id, { label, after })
                        onChanged?.()
                      }
                    : undefined
                }
                onRemoveStep={
                  // ELI-27: removing a step deletes data — admins only (the
                  // server refuses anyone else; this only hides the button).
                  card.editable && admin
                    ? async (step) => {
                        await api.removeProcessStep(card.id, step.key)
                        onChanged?.()
                      }
                    : undefined
                }
                summary={
                  assessing === card.id ? undefined : (
                    <CandidateSummary
                      card={card}
                      onEdit={card.editable ? () => setAssessing(card.id) : undefined}
                    />
                  )
                }
              >
                {card.salaryFit && <SalaryVerdict fit={card.salaryFit} />}
                {assessing === card.id ? (
                  <AssessmentEditor
                    card={card}
                    onClose={() => setAssessing(null)}
                    onSaved={() => onChanged?.()}
                  />
                ) : card.assessment ? (
                  <>
                    <AssessmentPanel assessment={card.assessment} />
                    {card.editable && (
                      <button
                        type="button"
                        onClick={() => setAssessing(card.id)}
                        className="mt-3 font-mono text-[12px] text-cockpit-faint transition-colors hover:text-mint-300"
                      >
                        {t('Auswertung bearbeiten')}
                      </button>
                    )}
                  </>
                ) : (
                  /* After the Qualifikationsgespräch this is the first thing
                     a recruiter writes down, and it used to be readable but
                     not writable: the endpoint existed, the form did not. */
                  <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-cockpit-line pt-5">
                    <p className="font-mono text-[12px] text-cockpit-faint">
                      {t('Noch keine Auswertung für dieses Mandat.')}
                    </p>
                    {card.editable && (
                      <button
                        type="button"
                        onClick={() => setAssessing(card.id)}
                        className="rounded-lg border border-cockpit-line px-2.5 py-1 font-mono text-[12px] text-cockpit-dim transition-colors hover:border-cockpit-edge hover:text-mint-300"
                      >
                        {t('Nach dem Gespräch erfassen')}
                      </button>
                    )}
                  </div>
                )}
                {card.editable && assessing !== card.id && (
                  <KiBewertung applicationId={card.id} onChanged={onChanged} />
                )}
              </ProcessCardPanel>
            ))
          )}
        </div>
      </section>

      <ActivityPanel mandate={mandate} />
      <SuchprofilPanel mandate={mandate} onChanged={onChanged} />
      {/* Keyed on the facts it is built from: a saved Suchprofil re-suggests,
          a re-render that changes nothing keeps the recruiter's picks. */}
      <LinkedInSearchPanel
        key={[
          mandate.id,
          mandate.title,
          mandate.location ?? '',
          ...mandate.mustHave,
          ...(mandate.certifications ?? []),
        ].join('|')}
        mandate={mandate}
      />

      {/* The mandate's own ledger. Its band and radius are hard filters, so
          "who widened the cap, and when" is the question this answers. */}
      {mandate.jobId && (
        <Panel className="px-6 py-5">
          <HistoryTrail entityType="job" entityId={mandate.jobId} />
        </Panel>
      )}

      {editing && (
        <StepEditor
          card={editing.card}
          step={editing.step}
          onClose={() => setEditing(null)}
          onSaved={() => onChanged?.()}
        />
      )}
    </div>
  )
}
