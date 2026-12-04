// ELI-97: "Next best offer — simply next action from laufenden Prozesse."
//
// „Nächste beste Aktionen“ read „Keine offenen Aktionen.“ in every signed-in
// workspace: nothing filled it. The next action of a running process is the
// step it is on — the same sentence the process row shows — so the list is
// one row per running process, the dated ones first.

import { beforeEach, describe, expect, it } from 'vitest'

import { setLang } from '@/i18n'

import { nextActionsFromCards } from './adapters'
import type { ProcessCard, ProcessStep } from './types'

const s = (key: string, label: string, state: ProcessStep['state'], scheduledAt: string | null = null): ProcessStep => ({
  key: key as ProcessStep['key'],
  label,
  state,
  scheduledAt,
})

const card = (id: string, name: string, steps: ProcessStep[]): ProcessCard => ({
  id,
  candidateRef: `#K-${id}`,
  candidateId: `k${id}`,
  candidateName: name,
  role: 'Java Developer',
  mandateRef: '#A-1',
  client: 'KVB',
  paceLabel: '',
  pacePro: 'demo',
  progress: { value: 10, provenance: 'live', source: '' },
  fee: { value: 0, provenance: 'demo', source: '' },
  steps,
})

describe('next best actions from running processes (ELI-97)', () => {
  beforeEach(() => setLang('de'))

  it('one action per running process, saying what is next and for whom', () => {
    const [a] = nextActionsFromCards([
      card('1', 'Anna Beispiel', [s('vorgestellt', 'Vorgestellt', 'done'), s('feedback-1', 'Feedback', 'current')]),
    ])
    expect(a.title).toBe('Anna Beispiel · Java Developer')
    expect(a.detail).toBe('Feedback ausstehend · KVB')
    expect(a.category).toBe('feedback')
    expect(a.provenance).toBe('live')
  })

  it('leaves out withdrawn and finished processes', () => {
    const out = nextActionsFromCards([
      card('1', 'Abgesagt', [s('vorgestellt', 'Vorgestellt', 'out')]),
      card('2', 'Fertig', [s('vertrag', 'Vertrag', 'done')]),
    ])
    expect(out).toEqual([])
  })

  it('an offer or contract step is closing work; other steps are process work', () => {
    const [offer, interview] = nextActionsFromCards([
      card('1', 'A', [s('final-vorb', 'Final-Vorb.', 'done'), s('offer', 'Offer & Zusage', 'current')]),
      card('2', 'B', [s('feedback-1', 'Feedback', 'done'), s('interview', 'Interviewtermin', 'current')]),
    ])
    expect(offer.category).toBe('abschluss')
    expect(interview.category).toBe('prozess')
  })

  it('dated next steps come first, earliest first; undated keep their order after', () => {
    const out = nextActionsFromCards([
      card('1', 'Ohne Termin', [s('interview', 'Interviewtermin', 'current')]),
      card('2', 'Später', [s('interview', 'Interviewtermin', 'current', '2026-12-20T09:00:00Z')]),
      card('3', 'Früher', [s('finaltermin', 'Finaltermin', 'current', '2026-12-10T09:00:00Z')]),
    ])
    expect(out.map((a) => a.title.split(' · ')[0])).toEqual(['Früher', 'Später', 'Ohne Termin'])
  })
})
