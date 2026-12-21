// ELI-84: "Vll ergänzen wir noch was der Status gerade ist z. B. Feedback
// ausstehend oder Interview am xx.xx.xxxx".
//
// One sentence per running process, read off the step it is on. The row in
// "Laufende Prozesse" is folded by default now, so this sentence is most of
// what a recruiter reads about a process — it has to name the thing that
// happens next, and the date when there is one.
//
// Steps are built by hand (not from `PROCESS_STEPS`) so the labels are fixed
// whatever language the module was imported in.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { setLang } from '@/i18n'
import type { ProcessJobDTO, ProcessStepDTO } from '@/api/types'

import { closingDealsFromCards, nextDate, processCardsFromSteps, processStatus } from './adapters'
import { PROCESS_STEPS } from './mock'
import type { ProcessCard, ProcessStep } from './types'

const s = (
  key: string,
  label: string,
  state: ProcessStep['state'],
  scheduledAt: string | null = null,
): ProcessStep => ({ key: key as ProcessStep['key'], label, state, scheduledAt })

const card = (steps: ProcessStep[]): ProcessCard => ({
  id: 'a1',
  candidateRef: '#K-1',
  candidateId: 'k1',
  candidateName: 'Michael Vogel',
  role: 'DevOps Lead',
  mandateRef: '#A-1',
  client: 'FinTech',
  paceLabel: '',
  pacePro: 'demo',
  progress: { value: 50, provenance: 'live', source: '' },
  fee: { value: 0, provenance: 'demo', source: '' },
  steps,
})

// 10:30 in Berlin, the recruiter's clock (see `dateTimeDe`).
const AT_1030 = '2026-12-14T09:30:00Z'
// Midnight in Berlin: how a date-only cell arrives — no time is shown.
const DATE_ONLY = '2026-12-13T23:00:00Z'

describe('processStatus — German', () => {
  beforeEach(() => setLang('de'))

  it('says feedback is outstanding when a feedback step is current', () => {
    expect(
      processStatus(
        card([s('vorgestellt', 'Vorgestellt', 'done'), s('feedback-1', 'Feedback', 'current')]),
      ),
    ).toBe('Feedback ausstehend')
    // The second feedback (after the interview) reads the same.
    expect(
      processStatus(card([s('interview', 'Interviewtermin', 'done'), s('feedback-2', 'Feedback', 'current')])),
    ).toBe('Feedback ausstehend')
  })

  it('names the interview with its full date and time', () => {
    expect(
      processStatus(card([s('vorgestellt', 'Vorgestellt', 'done'), s('interview', 'Interviewtermin', 'current', AT_1030)])),
    ).toBe('Interview am 14.12.2026 · 10:30')
  })

  it('leaves the time off a date-only appointment', () => {
    expect(processStatus(card([s('interview', 'Interviewtermin', 'current', DATE_ONLY)]))).toBe(
      'Interview am 14.12.2026',
    )
  })

  it('calls the final appointment a Finaltermin', () => {
    expect(processStatus(card([s('finaltermin', 'Finaltermin', 'current', DATE_ONLY)]))).toBe(
      'Finaltermin am 14.12.2026',
    )
  })

  it('treats an extra interview round as an interview', () => {
    expect(
      processStatus(card([s('interviewtermin_3', 'Interviewtermin 3', 'current', DATE_ONLY)])),
    ).toBe('Interview am 14.12.2026')
  })

  it('names a custom step by its own label — it is an appointment too', () => {
    expect(
      processStatus(card([s('custom_probearbeitstag', 'Probearbeitstag', 'current', DATE_ONLY)])),
    ).toBe('Probearbeitstag am 14.12.2026')
  })

  it('says the appointment is not set yet when it has no date', () => {
    expect(processStatus(card([s('interview', 'Interviewtermin', 'current')]))).toBe(
      'Termin offen: Interviewtermin',
    )
  })

  it('keeps the withdrawn note, naming the step it ended on', () => {
    expect(
      processStatus(
        card([s('vorgestellt', 'Vorgestellt', 'done'), s('feedback-1', 'Feedback', 'out'), s('interview', 'Interviewtermin', 'pending')]),
      ),
    ).toBe('Abgesagt · Feedback')
  })

  it('waits on a milestone', () => {
    expect(processStatus(card([s('offer', 'Offer & Zusage', 'done'), s('vertrag', 'Vertrag', 'current')]))).toBe(
      'wartet auf Vertrag',
    )
  })

  it('reads a blocked step as the one in play (demo cards)', () => {
    expect(
      processStatus(card([s('final-vorb', 'Final-Vorb.', 'done'), s('offer', 'Offer & Zusage', 'blocked'), s('vertrag', 'Vertrag', 'pending')])),
    ).toBe('wartet auf Offer & Zusage')
  })

  // ELI-87: "Hier steht wartet auf: Vorgestellt → richtig wäre dann: Wartet
  // auf Feedback oder Ist vorgestellt." A past participle after "wartet auf"
  // is not German, and the sentence must not claim more than the record does.
  it('says the presentation is still open while Vorgestellt is not ticked', () => {
    expect(
      processStatus(card([s('vorgestellt', 'Vorgestellt', 'current'), s('feedback-1', 'Feedback', 'pending')])),
    ).toBe('Noch nicht vorgestellt')
  })

  it('a presentation with a Termin still ahead and no tick is planned', () => {
    vi.useFakeTimers({ now: new Date('2026-12-04T12:00:00Z') })
    expect(
      processStatus(card([s('vorgestellt', 'Vorgestellt', 'current', AT_1030), s('feedback-1', 'Feedback', 'pending')])),
    ).toBe('Vorstellung geplant am 14.12.2026 · 10:30')
  })

  // ELI-98: "Vorstellung nicht geplant sondern durchgeführt, notion of
  // time." A presentation dated 10.11. read "geplant" on 04.12. — once its
  // date has passed, it happened; nobody plans a presentation for last month.
  it('a presentation whose date has passed reads as done, with its date', () => {
    vi.useFakeTimers({ now: new Date('2026-12-15T08:00:00Z') })
    expect(
      processStatus(card([s('vorgestellt', 'Vorgestellt', 'current', AT_1030), s('feedback-1', 'Feedback', 'pending')])),
    ).toBe('Vorgestellt am 14.12.2026 · 10:30')
  })

  afterEach(() => vi.useRealTimers())

  it('once Vorgestellt is ticked, the client feedback is outstanding', () => {
    expect(
      processStatus(card([s('vorgestellt', 'Vorgestellt', 'done'), s('feedback-1', 'Feedback', 'current')])),
    ).toBe('Feedback ausstehend')
  })

  it('names the preparation steps without an abbreviation or a participle', () => {
    expect(
      processStatus(card([s('interview', 'Interviewtermin', 'done'), s('vorbereitung', 'Interview-Vorb.', 'current')])),
    ).toBe('Interview-Vorbereitung offen')
    expect(
      processStatus(card([s('finaltermin', 'Finaltermin', 'done'), s('final-vorb', 'Final-Vorb.', 'current')])),
    ).toBe('Final-Vorbereitung offen')
  })

  it('never says "wartet auf" before a label it does not know', () => {
    expect(processStatus(card([s('weitergeleitet', 'Weitergeleitet', 'current')]))).toBe(
      'Offen: Weitergeleitet',
    )
  })

  it('no default step reads "wartet auf <Partizip>"', () => {
    // Keys from the template, German labels by hand: the template's labels
    // are fixed in whatever language the module was first imported in.
    const de: Record<string, string> = {
      vorgestellt: 'Vorgestellt',
      'feedback-1': 'Feedback',
      interview: 'Interviewtermin',
      vorbereitung: 'Interview-Vorb.',
      'feedback-2': 'Feedback',
      finaltermin: 'Finaltermin',
      'final-vorb': 'Final-Vorb.',
      offer: 'Offer & Zusage',
      vertrag: 'Vertrag',
    }
    const said = PROCESS_STEPS.map((st) => processStatus(card([s(st.key, de[st.key], 'current')])))
    expect(said).toEqual([
      'Noch nicht vorgestellt',
      'Feedback ausstehend',
      'Termin offen: Interviewtermin',
      'Interview-Vorbereitung offen',
      'Feedback ausstehend',
      'Termin offen: Finaltermin',
      'Final-Vorbereitung offen',
      'wartet auf Offer & Zusage',
      'wartet auf Vertrag',
    ])
  })

  it('a later step done means the earlier unticked one is not in play', () => {
    // T's card: Vorgestellt has a Termin and no tick, the client feedback
    // is in, the interview is the step the bar marks as current.
    expect(
      processStatus(
        card([
          s('vorgestellt', 'Vorgestellt', 'pending', AT_1030),
          s('feedback-1', 'Feedback', 'done'),
          s('interview', 'Interviewtermin', 'current'),
          s('vorbereitung', 'Interview-Vorb.', 'pending'),
        ]),
      ),
    ).toBe('Termin offen: Interviewtermin')
  })

  it('says a process with every step done is complete', () => {
    expect(processStatus(card([s('vertrag', 'Vertrag', 'done')]))).toBe('Abgeschlossen')
  })
})

describe('processStatus — English', () => {
  beforeEach(() => setLang('en'))
  afterEach(() => vi.useRealTimers())

  it('translates every sentence, dates day-first', () => {
    // Before the dates, as in the German case: from 15.12. on a dated
    // presentation reads "Presented on" (ELI-98), and this test went red.
    vi.useFakeTimers({ now: new Date('2026-12-04T12:00:00Z') })
    expect(processStatus(card([s('feedback-1', 'Feedback', 'current')]))).toBe('Feedback pending')
    expect(processStatus(card([s('interview', 'Interview', 'current', DATE_ONLY)]))).toBe(
      'Interview on 14/12/2026',
    )
    expect(processStatus(card([s('finaltermin', 'Final interview', 'current', DATE_ONLY)]))).toBe(
      'Final interview on 14/12/2026',
    )
    expect(processStatus(card([s('interview', 'Interview', 'current')]))).toBe(
      'Appointment not set: Interview',
    )
    expect(processStatus(card([s('vertrag', 'Contract', 'done')]))).toBe('Completed')
    expect(processStatus(card([s('vorgestellt', 'Presented', 'current')]))).toBe('Not presented yet')
    expect(processStatus(card([s('vorgestellt', 'Presented', 'current', DATE_ONLY)]))).toBe(
      'Presentation planned for 14/12/2026',
    )
  })
})

describe('nextDate — the date column of the folded row', () => {
  beforeEach(() => setLang('de'))

  it('names a later scheduled appointment the status sentence does not', () => {
    expect(
      nextDate(card([s('feedback-2', 'Feedback', 'current'), s('finaltermin', 'Finaltermin', 'pending', AT_1030)])),
    ).toBe('Finaltermin · 14.12.2026 · 10:30')
  })

  it('ignores the date of an earlier step the process has moved past', () => {
    expect(
      nextDate(
        card([
          s('vorgestellt', 'Vorgestellt', 'pending', AT_1030),
          s('feedback-1', 'Feedback', 'done'),
          s('interview', 'Interviewtermin', 'current'),
        ]),
      ),
    ).toBeNull()
  })

  it('stays empty when the status sentence already carries the date', () => {
    expect(nextDate(card([s('interview', 'Interviewtermin', 'current', AT_1030)]))).toBeNull()
  })

  it('stays empty for a withdrawn process and when nothing is scheduled', () => {
    expect(
      nextDate(card([s('feedback-1', 'Feedback', 'out'), s('interview', 'Interviewtermin', 'pending', AT_1030)])),
    ).toBeNull()
    expect(nextDate(card([s('feedback-1', 'Feedback', 'current')]))).toBeNull()
  })
})

describe('one rule for every place that states the status', () => {
  beforeEach(() => setLang('de'))

  const dto = (steps: ProcessStepDTO[], order: string[]): ProcessJobDTO[] => [
    {
      job_id: 'j1',
      job_title: 'DevOps Lead',
      company_id: 'c1',
      company_name: 'FinTech',
      location: null,
      must_have_skills: [],
      salary_min: null,
      salary_max: null,
      salary_currency: null,
      status: 'open',
      candidates: [
        {
          application_id: 'a1',
          candidate_id: 'k1',
          candidate_name: 'Michael Vogel',
          stage: 'interview',
          presented_at: null,
          next_appointment: null,
          note: null,
          steps,
          step_order: order,
          assessment: null,
          salary_fit: null,
        },
      ],
    },
  ]
  const row = (step_key: string, extra: Partial<ProcessStepDTO> = {}): ProcessStepDTO => ({
    step_key,
    label: step_key,
    kind: 'milestone',
    scheduled_at: null,
    done_at: null,
    outcome: 'open',
    note: null,
    ...extra,
  })

  it('a live card from the tracker gets its sentence from processStatus', () => {
    const [c] = processCardsFromSteps(
      dto(
        [row('vorgestellt', { done_at: '2026-11-01T00:00:00Z' }), row('interview', { scheduled_at: DATE_ONLY })],
        ['vorgestellt', 'interview'],
      ),
      [],
    )
    expect(processStatus(c)).toBe('Interview am 14.12.2026')
  })

  it('ELI-87: a live card whose feedback is in but Vorgestellt only has a Termin', () => {
    const [c] = processCardsFromSteps(
      dto(
        [
          row('vorgestellt', { scheduled_at: '2026-11-30T15:08:00Z' }),
          row('feedback-1', { kind: 'feedback', outcome: 'pass', done_at: '2026-11-30T17:28:00Z' }),
        ],
        ['vorgestellt', 'feedback-1', 'interview', 'vorbereitung'],
      ),
      [],
    )
    // The bar marks the interview as current; the sentence says the same.
    const current = c.steps.find((st) => st.state === 'current')
    expect(current?.key).toBe('interview')
    expect(processStatus(c)).toBe(`Termin offen: ${current?.label}`)
  })

  it('"Kurz vor Abschluss" states the same sentence', () => {
    const c = card([
      s('vorgestellt', 'Vorgestellt', 'done'),
      s('feedback-1', 'Feedback', 'done'),
      s('interview', 'Interviewtermin', 'done'),
      s('vorbereitung', 'Interview-Vorb.', 'done'),
      s('feedback-2', 'Feedback', 'done'),
      s('finaltermin', 'Finaltermin', 'done'),
      s('final-vorb', 'Final-Vorb.', 'done'),
      s('offer', 'Offer & Zusage', 'current'),
      s('vertrag', 'Vertrag', 'pending'),
    ])
    expect(closingDealsFromCards([c])[0].timing).toBe(processStatus(c))
  })
})
