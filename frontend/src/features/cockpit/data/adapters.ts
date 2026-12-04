// Backend DTOs → cockpit view models.
//
// Same role as src/api/adapters.ts for the light views: keep the presentation
// layer stable while the data source moves. Everything produced here is tagged
// `live`; fields the backend has no concept of stay on the mock baseline.

import { locale } from '@/i18n/format'

import { t } from '@/i18n'

import type {
  ApplicationDTO,
  CandidateDTO,
  CompanyDTO,
  DwellStageDTO,
  JobDTO,
  MatchResultDTO,
  PipelineBoardDTO,
  ProcessCandidateDTO,
  ProcessJobDTO,
  ProcessStepDTO,
} from '@/api/types'
import { buildSteps, PROCESS_STEPS } from './mock'
import { isLive } from '../ui/jobStatus'

/** Mirrors `EXTRA_ROUND_PREFIX` in the backend's `pipeline/steps.py`: a
 *  second or third interview round arrives as "interviewtermin_3". */
const EXTRA_ROUND_PREFIX = 'interviewtermin_'

/** The label to SHOW for a step key.
 *
 *  Our table first, the server's text only for a step it invented. The
 *  backend's nine labels are the canonical German ones (`pipeline/steps.py`),
 *  so taking `row.label` quietly undid the translation: the demo tracker read
 *  "Feedback · Interview · Contract" while a live one read "Feedback Kunde ·
 *  Interviewtermin · Vertrag" in the same English session. Nothing static can
 *  catch that — the literal IS wrapped in `t()`, the wrong string just wins at
 *  runtime, and only against live data.
 *
 *  A key we do not know is a step the backend made up, and those divide: an
 *  extra interview round is generated and gets translated with its number
 *  kept, while a custom step is the word the recruiter typed
 *  ("Probearbeitstag") and is their text, not our copy — it survives
 *  untranslated.
 *
 *  This lives in one function because it first shipped as two: the tracker's
 *  own steps were fixed and the status note was not, so a withdrawn process read
 *  "Withdrawn · Feedback Kunde" for one more deploy.
 */
export function stepLabel(key: string, serverLabel?: string | null): string {
  const known = PROCESS_STEPS.find((s) => s.key === key)?.label
  if (known) return known
  if (key.startsWith(EXTRA_ROUND_PREFIX)) {
    return t('Interviewtermin {n}', { n: key.slice(EXTRA_ROUND_PREFIX.length) })
  }
  return serverLabel || key
}
import {
  demo,
  live,
  type CandidateAssessment,
  type CandidateProfile,
  type ClosingDeal,
  type Figure,
  type JobScore,
  type Mandate,
  type NextAction,
  type ProcessCard,
  type ProcessStep,
} from './types'

/**
 * Backend `PipelineStage` → index of the furthest *done* step in the cockpit's
 * nine-step process (see PROCESS_STEPS in mock.ts).
 *
 * The mockup's process is the post-presentation half of a placement, so the three
 * pre-presentation stages and `rejected` have no card on this board and are
 * absent from this table. Steps between two anchors (Feedback, Vorbereitung,
 * Final-Vorb., Finaltermin) have no backend representation yet and therefore
 * render as pending.
 *
 * Widening backend/app/domain/common/enums.py::PipelineStage later is a
 * one-entry-per-stage change here and nothing else.
 */
export const STAGE_TO_STEP: Record<string, number> = {
  presented: 0, // Vorgestellt
  interview: 3, // … through Interview
  placed: 8, // all nine done
}

/** Stages that belong on "Laufende Prozesse" at all. */
export const isRunningStage = (stage: string): boolean => stage in STAGE_TO_STEP

/**
 * Placement fee as a share of the role's upper salary band. There is no fee model
 * in the backend, so this is a single named assumption rather than a figure
 * scattered through the UI — change it here, or delete it once real fee data
 * lands, and every Fee-Potenzial in the cockpit follows.
 */
export const FEE_RATE = 0.22

const feeFromJob = (job: JobDTO | undefined): Figure =>
  job?.salary_max
    ? demo(
        Math.round((job.salary_max * FEE_RATE) / 1000) * 1000,
        t('{pct} % von € {cap} (Annahme, kein Honorarmodell)', { pct: Math.round(FEE_RATE * 100), cap: job.salary_max.toLocaleString(locale()) }),
      )
    : demo(0, t('Kein Gehaltsband am Mandat hinterlegt'))

/** Short mandate reference from a uuid — "#A-1f4c" reads like the mockup's ids. */
const mandateRef = (jobId: string): string => `#A-${jobId.slice(0, 4)}`
const candidateRef = (candidateId: string): string => `#K-${candidateId.slice(0, 4)}`

/**
 * "Ø N T bis Offer" — how long the record says it takes to get from presentation
 * to an offer, summed over the dwell times of the stages in between.
 */
export function paceLabel(dwell: DwellStageDTO[]): { label: string; provenance: 'live' | 'demo' } {
  const relevant = dwell.filter((d) => d.key === 'presented' || d.key === 'interview')
  const days = Math.round(relevant.reduce((sum, d) => sum + d.avg_days, 0))
  // Zero is not a measurement: with one week of imported history the dwell
  // query returns rows whose average is 0, and "Ø 0 T bis Offer" reads like a
  // claim that placements are instant.
  if (relevant.length === 0 || days === 0) {
    return { label: t('Ø — T bis Offer'), provenance: 'demo' }
  }
  return { label: t('Ø {days} T bis Offer', { days }), provenance: 'live' }
}

/** Progress ring: share of the nine steps that are done. */
const progressFor = (reached: number): number =>
  Math.round(((reached + 1) / PROCESS_STEPS.length) * 100)

/**
 * Join the board against candidates, jobs and companies into process cards.
 * Applications whose stage is pre-presentation or rejected are dropped, matching
 * what the mockup's "Laufende Prozesse" actually shows.
 */
export function toProcessCards(
  board: PipelineBoardDTO,
  candidates: CandidateDTO[],
  jobs: JobDTO[],
  companies: CompanyDTO[],
  dwell: DwellStageDTO[],
): ProcessCard[] {
  const byCandidate = new Map(candidates.map((c) => [c.id, c]))
  const byJob = new Map(jobs.map((j) => [j.id, j]))
  const byCompany = new Map(companies.map((co) => [co.id, co]))
  const pace = paceLabel(dwell)

  const apps: ApplicationDTO[] = board.columns
    .filter((col) => isRunningStage(col.stage))
    .flatMap((col) => col.applications)

  return apps
    .map((app) => {
      const reached = STAGE_TO_STEP[app.stage]
      const candidate = byCandidate.get(app.candidate_id)
      const job = byJob.get(app.job_id)
      const company = job ? byCompany.get(job.client_company_id) : undefined
      // A placed application has nothing left to mark; anything earlier is
      // waiting on the next step.
      const marker = reached === PROCESS_STEPS.length - 1 ? 'pending' : 'current'

      return {
        id: app.id,
        jobId: job?.id,
        candidateRef: candidateRef(app.candidate_id),
        candidateId: app.candidate_id,
        candidateName: candidate?.full_name ?? t('Unbekannt'),
        role: job?.title ?? candidate?.current_title ?? '—',
        mandateRef: job ? mandateRef(job.id) : '#A-????',
        client: company?.name ?? job?.location ?? '—',
        paceLabel: pace.label,
        pacePro: pace.provenance,
        progress: live(progressFor(reached), t('Aus der Pipeline-Stage abgeleitet')),
        fee: feeFromJob(job),
        steps: buildSteps(reached, marker),
      } satisfies ProcessCard
    })
    // Furthest along first, like the mockup.
    .sort((a, b) => b.progress.value - a.progress.value)
}

/**
 * Cards from the recruiter's own tracker (`/pipeline/processes`).
 *
 * This is the faithful path: the backend stores a row per step with its date
 * and its verdict, so a card can say "presented 28.07., interview 14.08.,
 * client said yes, final 17.09." instead of the single word "interview".
 * `toProcessCards` above is the older, coarser join and stays for workspaces
 * that have applications but no steps yet.
 *
 * Three states carry the tracker's meaning: a green cell is `done`, a red one
 * is `out` (the process ended there), and the first unfinished step after the
 * last done one is what we are waiting on.
 */
export function processCardsFromSteps(
  processes: ProcessJobDTO[],
  dwell: DwellStageDTO[],
): ProcessCard[] {
  const pace = paceLabel(dwell)
  const cards: ProcessCard[] = []

  for (const job of processes) {
    for (const person of job.candidates) {
      const byKey = new Map(person.steps.map((s) => [s.step_key, s]))
      const out = person.steps.find((s) => s.outcome === 'out')

      // The nine are a TEMPLATE, not the process: this run may have taken a
      // step out and added one of its own. The SERVER says what the order is
      // — deriving it here as well is how the two drift, and a step rendered
      // one slot off is worse than one not rendered at all. The template is
      // the fallback for a backend that does not send it yet.
      const keys: string[] =
        person.step_order && person.step_order.length > 0
          ? person.step_order
          : PROCESS_STEPS.map((s) => s.key)

      let reached = -1
      const steps: ProcessStep[] = keys.map((key, i) => {
        const row = byKey.get(key)
        const label = stepLabel(key, row?.label)
        const done = !!row && (row.done_at !== null || row.outcome === 'pass')
        if (done) reached = i
        const state: ProcessStep['state'] =
          row?.outcome === 'out' ? 'out' : done ? 'done' : 'pending'
        return {
          key: key as ProcessStep['key'],
          label,
          state,
          chips: stepChips(key, row),
          meta: stepMeta(row),
          scheduledAt: row?.scheduled_at ?? null,
          doneAt: row?.done_at ?? null,
          outcome: (row?.outcome as ProcessStep['outcome']) ?? 'open',
          note: row?.note ?? null,
        }
      })
      // The step after the last completed one is the one in play — unless the
      // process is over, in which case nothing is.
      const next = steps.findIndex((s, i) => i > reached && s.state === 'pending')
      if (!out && next !== -1) {
        steps[next] = {
          ...steps[next],
          state: byKey.get(steps[next].key)?.scheduled_at ? 'current' : 'current',
        }
      }

      cards.push({
        id: person.application_id,
        jobId: job.job_id,
        candidateRef: candidateRef(person.candidate_id),
        candidateId: person.candidate_id,
        candidateName: person.candidate_name,
        role: job.job_title,
        mandateRef: mandateRef(job.job_id),
        client: job.company_name ?? '—',
        paceLabel: pace.label,
        pacePro: pace.provenance,
        progress: live(
          Math.round(((reached + 1) / steps.length) * 100),
          t('Aus den abgehakten Prozess-Schritten'),
        ),
        // ELI-64: the Honorar entered on the Vertrag step is a fact; with
        // none entered there is still no fee model to estimate one from.
        fee:
          person.fee_eur != null
            ? live(person.fee_eur, t('Honorar, eingetragen beim Schritt „Vertrag“'))
            : demo(0, t('Kein Honorarmodell hinterlegt')),
        feeEur: person.fee_eur ?? null,
        steps,
        editable: true,
        assessment: toAssessment(person.assessment),
        profile: toProfile(person.profile),
        salaryFit:
          person.salary_fit && person.salary_fit.status !== 'unknown'
            ? {
                status: person.salary_fit.status,
                detail: person.salary_fit.detail ?? undefined,
              }
            : undefined,
      })
    }
  }

  // Grouped by mandate (the tracker's own shape), furthest along first inside.
  return cards.sort(
    (a, b) =>
      a.mandateRef.localeCompare(b.mandateRef) || b.progress.value - a.progress.value,
  )
}

/** The design's sub-chips under a step: who has delivered.
 *
 *  The record holds ONE verdict per step, and the tracker's green/red cell is
 *  the CLIENT's (see backend `pipeline/steps.py`). So the Kunde chip lights
 *  from that verdict and the Kandidat chip stays unlit until there is a field
 *  that actually records what the candidate said — lighting both would claim
 *  feedback nobody collected. "Offer & Zusage" is a single milestone in this
 *  model, so both of its chips follow it.
 */
function stepChips(
  key: string,
  row: ProcessStepDTO | undefined,
): ProcessStep['chips'] {
  const passed = row?.outcome === 'pass'
  if (key === 'feedback-1') return [{ label: t('Kunde'), done: passed }]
  if (key === 'feedback-2') {
    return [
      { label: t('Kand.'), done: false },
      { label: t('Kunde'), done: passed },
    ]
  }
  if (key === 'offer') {
    const done = passed || !!row?.done_at
    return [
      { label: 'Offer', done },
      { label: t('Zusage'), done },
    ]
  }
  return undefined
}

function toProfile(
  dto: ProcessCandidateDTO['profile'],
): CandidateProfile | undefined {
  if (!dto) return undefined
  return {
    summary: dto.profile_summary,
    focusAreas: dto.focus_areas ?? [],
    technicalProfile: dto.technical_profile,
    noticePeriod: dto.notice_period,
    availability: dto.availability,
    motivation: dto.motivation,
    interviewAvailability: dto.interview_availability,
    education: dto.education ?? [],
    otherNotes: dto.other_notes,
    otherProcesses: dto.other_processes,
    otherProcessCompanies: dto.other_process_companies ?? [],
    salaryMinimum: dto.salary_minimum,
    salaryExpectation: dto.salary_expectation,
    currentSalary: dto.current_salary,
    salaryCurrency: dto.salary_currency,
  }
}

function toAssessment(
  dto: ProcessCandidateDTO['assessment'],
): CandidateAssessment | undefined {
  if (!dto) return undefined
  return {
    fitScore: dto.fit_score,
    verdict: dto.verdict,
    strengths: dto.strengths ?? [],
    risks: dto.risks ?? [],
    clientSummary: dto.client_summary,
    technologies: dto.technologies ?? [],
    basis: dto.basis,
    assessedAt: dto.assessed_at,
  }
}

/**
 * The cards, grouped into mandates — the cockpit's per-job view.
 *
 * Grouping runs off the cards rather than the DTOs so the demo baseline gets
 * the view too: a card with no `jobId` is grouped by its mandate ref and the
 * Suchprofil simply stays empty. The alternative — a per-job view that exists
 * only when the backend answers — would make the switch appear and disappear.
 */
/** The step from which a process counts as "kurz vor Abschluss". */
const CLOSING_FROM = PROCESS_STEPS.findIndex((s) => s.key === 'finaltermin')
const SIGNED = PROCESS_STEPS.findIndex((s) => s.key === 'vertrag')
/** Enough to see where the money is; more would be a pipeline list. */
const CLOSING_LIMIT = 4

/**
 * "Kurz vor Abschluss" from the real board.
 *
 * It was two invented rows with invented fees, so the one number a recruiter
 * would act on — who is about to sign — came from `mock.ts`. The processes
 * are in the record, and the step a process has reached is a fact: a run that
 * has had its final appointment and not yet a contract is what the panel
 * claims to show.
 *
 * What stays `demo` is what the backend genuinely cannot say: there is no
 * Honorarmodell, so the fee is unknown, and no signal store, so the chance is
 * DERIVED from the steps rather than learned. Both carry their marker; the
 * people and the stage do not, because those are real.
 */
export function closingDealsFromCards(cards: ProcessCard[]): ClosingDeal[] {
  return cards
    .filter((card) => {
      if (!card.candidateId) return false
      if (card.steps.some((s) => s.state === 'out')) return false
      const done = card.steps.map((s, i) => (s.state === 'done' ? i : -1))
      const reached = Math.max(-1, ...done)
      return reached >= CLOSING_FROM && reached < SIGNED
    })
    .sort((a, b) => b.progress.value - a.progress.value)
    .slice(0, CLOSING_LIMIT)
    .map((card) => ({
      id: card.id,
      candidateRef: card.candidateRef,
      candidateId: card.candidateId,
      candidateName: card.candidateName,
      jobId: card.jobId,
      mandateRef: card.mandateRef,
      client: card.client,
      fee: card.fee,
      timing: processStatus(card),
      chance: demo(
        card.progress.value,
        t('Aus den abgehakten Schritten abgeleitet — keine gelernte Abschlusschance'),
      ),
    }))
}

/** The step a process is on: the first open one AFTER the last done one —
 *  the same rule `processCardsFromSteps` uses to mark `current`, so the
 *  sentence and the step bar never name different steps. A demo card marks
 *  it `blocked` rather than `current`, and a live one may have none marked.
 *
 *  ELI-87: "the first one not done" read an unticked "Vorgestellt" as the
 *  step in play on a card whose client feedback was already in — the bar
 *  showed the interview as current, the row said "wartet auf Vorgestellt".
 *  A later step done means the process has moved past the earlier one. */
function stepInPlay(card: ProcessCard): ProcessStep | undefined {
  let lastDone = -1
  card.steps.forEach((s, i) => {
    if (s.state === 'done') lastDone = i
  })
  return card.steps.find(
    (s, i) =>
      i > lastDone && (s.state === 'current' || s.state === 'blocked' || s.state === 'pending'),
  )
}

/** ELI-87: what a milestone in play says, per step. "wartet auf {step}" read
 *  "wartet auf Vorgestellt" — a participle, and a claim the record does not
 *  make. Each default milestone gets its own sentence; a step the backend
 *  made up gets a neutral "Offen: …", whatever its label's grammar. */
function milestoneStatus(step: ProcessStep): string {
  switch (step.key) {
    case 'vorgestellt':
      // A Termin ahead on Vorgestellt is a planned presentation. ELI-98:
      // once its date has passed, it took place — "geplant am 10.11." read on
      // 04.12. is wrong ("notion of time"), whether or not the tick was set.
      if (!step.scheduledAt) return t('Noch nicht vorgestellt')
      return new Date(step.scheduledAt).getTime() <= Date.now()
        ? t('Vorgestellt am {when}', { when: dateTimeDe(step.scheduledAt, { year: true }) })
        : t('Vorstellung geplant am {when}', { when: dateTimeDe(step.scheduledAt, { year: true }) })
    case 'vorbereitung':
      return t('Interview-Vorbereitung offen')
    case 'final-vorb':
      return t('Final-Vorbereitung offen')
    case 'offer':
      return t('wartet auf Offer & Zusage')
    case 'vertrag':
      return t('wartet auf Vertrag')
    default:
      return t('Offen: {step}', { step: step.label })
  }
}

/** Mirrors `kind_for` in the backend's `pipeline/steps.py`: which steps are a
 *  client's verdict, and which carry a date. A custom step is an appointment
 *  there too ("Probearbeitstag am 14.10." is why one gets added). */
function stepKind(key: string): 'feedback' | 'appointment' | 'milestone' {
  if (key === 'feedback-1' || key === 'feedback-2') return 'feedback'
  if (
    key === 'interview' ||
    key === 'finaltermin' ||
    key.startsWith(EXTRA_ROUND_PREFIX) ||
    key.startsWith('custom_')
  ) {
    return 'appointment'
  }
  return 'milestone'
}

/**
 * ELI-84: where a process stands, as one sentence — "Feedback ausstehend",
 * "Interview am 14.12.2026 · 10:30", "Termin offen: Finaltermin",
 * "Abgesagt · Feedback", "Noch nicht vorgestellt", "wartet auf Vertrag".
 *
 * Read off the step in play, so the folded row, the open card and "Kurz vor
 * Abschluss" say the same thing. It replaces `statusNote`, which the adapter
 * filled from `next_appointment` — a date with no step attached, so
 * "Nächster Termin 14.12." never said WHAT was on the 14th.
 */
export function processStatus(card: ProcessCard): string {
  const out = card.steps.find((s) => s.state === 'out')
  if (out) return `${t('Abgesagt')} · ${out.label}`

  const step = stepInPlay(card)
  if (!step) return t('Abgeschlossen')

  const kind = stepKind(step.key)
  if (kind === 'feedback') return t('Feedback ausstehend')
  if (kind === 'appointment') {
    if (!step.scheduledAt) return t('Termin offen: {step}', { step: step.label })
    const when = dateTimeDe(step.scheduledAt, { year: true })
    if (step.key === 'finaltermin') return t('Finaltermin am {when}', { when })
    if (step.key === 'interview' || step.key.startsWith(EXTRA_ROUND_PREFIX)) {
      return t('Interview am {when}', { when })
    }
    return t('{step} am {when}', { step: step.label, when })
  }
  return milestoneStatus(step)
}

/** ELI-97: "Next best offer — simply next action from laufenden Prozesse".
 *  One action per running process: the step it is on, in the same sentence
 *  the process row shows. Withdrawn and finished runs have no next action.
 *  Dated steps first, earliest first; undated ones after, in board order. */
export function nextActionsFromCards(cards: ProcessCard[]): NextAction[] {
  const out: { action: NextAction; at: number }[] = []
  for (const card of cards) {
    if (card.steps.some((st) => st.state === 'out')) continue
    const step = stepInPlay(card)
    if (!step) continue
    const kind = stepKind(step.key)
    const category: NextAction['category'] =
      kind === 'feedback' ? 'feedback' : step.key === 'offer' || step.key === 'vertrag' ? 'abschluss' : 'prozess'
    out.push({
      at: step.scheduledAt ? new Date(step.scheduledAt).getTime() : Number.POSITIVE_INFINITY,
      action: {
        id: `process-${card.id}`,
        title: `${card.candidateName} · ${card.role}`,
        detail: `${processStatus(card)} · ${card.client}`,
        category,
        provenance: 'live',
      },
    })
  }
  // Array.prototype.sort is stable: undated runs keep their board order.
  return out.sort((a, b) => a.at - b.at).map((x) => x.action)
}

/** The date column of the folded row: the next appointment that is set,
 *  unless the status sentence already names it — "Feedback ausstehend" next
 *  to "Finaltermin · 14.12.2026" says both things a recruiter plans around.
 *  Nothing for a withdrawn process: its later dates will not happen. */
export function nextDate(card: ProcessCard): string | null {
  if (card.steps.some((s) => s.state === 'out')) return null
  const inPlay = stepInPlay(card)
  if (!inPlay) return null
  // Only what lies ahead: an earlier step the process moved past (ELI-87's
  // unticked "Vorgestellt" with a Termin) is not the next appointment.
  const from = card.steps.indexOf(inPlay)
  const next = card.steps.find(
    (s, i) => i > from && s.state !== 'done' && s.scheduledAt,
  )
  if (!next?.scheduledAt) return null
  return `${next.label} · ${dateTimeDe(next.scheduledAt, { year: true })}`
}

export function mandatesFromCards(
  cards: ProcessCard[],
  jobs: ProcessJobDTO[] = [],
): Mandate[] {
  const profile = new Map(jobs.map((j) => [j.job_id, j]))
  const out = new Map<string, Mandate>()

  for (const card of cards) {
    const id = card.jobId ?? card.mandateRef
    const dto = card.jobId ? profile.get(card.jobId) : undefined
    const mandate = out.get(id) ?? {
      id,
      jobId: card.jobId,
      ref: card.mandateRef,
      title: card.role,
      client: card.client,
      companyId: dto?.company_id ?? undefined,
      managerId: dto?.manager_id ?? undefined,
      location: dto?.location ?? null,
      mustHave: dto?.must_have_skills ?? [],
      salaryMin: dto?.salary_min ?? null,
      salaryMax: dto?.salary_max ?? null,
      salaryCurrency: dto?.salary_currency ?? null,
      status: dto?.status ?? null,
      cards: [],
    }
    mandate.cards.push(card)
    out.set(id, mandate)
  }

  // Furthest-along mandate first, the way the design orders the cockpit list:
  // the search closest to a placement is the one worth looking at. Ties go to
  // the busier mandate, then alphabetically so the order is stable.
  const best = (m: Mandate) => Math.max(...m.cards.map((c) => c.progress.value))
  return [...out.values()].sort(
    (a, b) =>
      best(b) - best(a) ||
      b.cards.length - a.cards.length ||
      a.title.localeCompare(b.title),
  )
}

/** A process still running: nobody has turned the candidate down (ELI-83). */
export function isActiveCard(card: ProcessCard): boolean {
  return !card.steps.some((s) => s.state === 'out')
}

/**
 * ELI-83: "In allen Ansichten sollen die aktiven Prozesse angezeigt werden."
 *
 * Only processes still running, on live mandates — not a finished
 * (`inactive`) mandate, not a lead from Markt, not a rejected candidate. A
 * mandate left with nobody running drops out. A mandate without a status (a
 * demo card, or a backend that does not send one) counts as live, the same
 * reading `isLive` gives it.
 *
 * `anyJobStatus` keeps every mandate the recruiter explicitly picked (the
 * shortlist from the Mandate list) and only drops the rejected processes.
 * Returns new objects; the input is untouched, so the per-mandate view still
 * has the full history.
 */
export function activeMandates(
  mandates: Mandate[],
  { anyJobStatus = false }: { anyJobStatus?: boolean } = {},
): Mandate[] {
  return mandates
    .filter((m) => anyJobStatus || isLive(m.status))
    .map((m) => ({ ...m, cards: m.cards.filter(isActiveCard) }))
    .filter((m) => m.cards.length > 0)
}

/**
 * A mandate from a JOB row, for the 67 that have nobody in process yet.
 *
 * `mandatesFromCards` can only see mandates someone is running on, which is
 * the right basis for "Laufende Prozesse" and the wrong one for choosing a
 * mandate to work on: a search with no candidates yet is exactly the one
 * that needs opening. The workspace then shows its Stammdaten and Suchprofil
 * with an empty process list, which is the truth about it.
 */
export function mandateFromJob(job: JobDTO, companyName: string | null): Mandate {
  return {
    id: job.id,
    jobId: job.id,
    ref: mandateRef(job.id),
    title: job.title,
    client: companyName ?? '—',
    companyId: job.client_company_id ?? undefined,
    managerId: job.manager_id ?? undefined,
    location: job.location ?? null,
    mustHave: job.must_have_skills ?? [],
    certifications: job.required_certifications ?? [],
    salaryMin: job.salary_min ?? null,
    salaryMax: job.salary_max ?? null,
    salaryCurrency: job.salary_currency ?? null,
    status: job.status ?? null,
    cards: [],
  }
}

/** The recruiter's clock. Appointments are agreed in German local time, and a
 *  cockpit that renders them in the viewer's zone would show a Munich
 *  interview at the wrong hour to anyone travelling. */
const TZ = 'Europe/Berlin'

/** "14.08. · 10:30", or the plain date when no time was agreed — midnight is
 *  how a date-only cell ("25.08.") arrives. `year` for a sentence that has to
 *  stand on its own ("Interview am 14.08.2026"). */
function dateTimeDe(iso: string, { year = false }: { year?: boolean } = {}): string {
  const when = new Date(iso)
  const date = when.toLocaleDateString(locale(), {
    day: '2-digit',
    month: '2-digit',
    ...(year ? { year: 'numeric' as const } : {}),
    timeZone: TZ,
  })
  const time = when.toLocaleTimeString(locale(), {
    hour: '2-digit',
    minute: '2-digit',
    timeZone: TZ,
  })
  return time === '00:00' ? date : `${date} · ${time}`
}

/**
 * The mono caption under a step: when it is (or was), and what was noted.
 *
 * Both, not one of them. The note used to be dropped whenever the step also
 * carried a done date, so a recruiter who wrote "blabla test" against a date
 * saw only the date and reasonably concluded the note had not saved.
 */
function stepMeta(row: ProcessStepDTO | undefined): string | undefined {
  if (!row) return undefined
  const when = row.scheduled_at ?? row.done_at
  const parts = [when ? dateTimeDe(when) : null, row.note].filter(Boolean)
  return parts.length > 0 ? parts.join(' · ') : undefined
}

/**
 * Besetzbarkeit per mandate: the mean of the top three candidate match scores
 * that cleared the job's hard filters. Scoring the *pool* against the mandate is
 * exactly what "how fillable is this?" means, and it comes straight out of the
 * existing matching engine — deterministic filters first, ranking after.
 */
export function toJobScores(jobs: JobDTO[], matches: (MatchResultDTO[] | null)[]): JobScore[] {
  return jobs
    .map((job, i) => {
      const passing = (matches[i] ?? [])
        .filter((m) => m.passed_hard_filters)
        .sort((a, b) => b.score - a.score)
        .slice(0, 3)

      const score =
        passing.length > 0
          ? live(
              Math.round((passing.reduce((s, m) => s + m.score, 0) / passing.length) * 100),
              t('Ø der {n} besten Matches, die alle harten Kriterien erfüllen', { n: passing.length }),
            )
          : live(0, t('Kein Kandidat erfüllt die harten Kriterien'))

      return {
        id: job.id,
        mandateRef: mandateRef(job.id),
        title: job.title,
        score,
        // Both need a learned-signal store the backend does not have. Rendered
        // as "—" rather than invented.
        delta: null,
        managerChance: null,
      } satisfies JobScore
    })
    .sort((a, b) => b.score.value - a.score.value)
}
