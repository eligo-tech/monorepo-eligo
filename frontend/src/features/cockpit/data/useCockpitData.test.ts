// A signed-in workspace must never show the demo book. Demo cards look like
// real processes but have nothing behind them to save to, so on a workspace
// with no processes yet they read as "editing is broken for this user"
// (2026-11-05, an empty second workspace next to a populated one).
//
// The demo floor stays for the no-login demo build only.

import { describe, expect, it } from 'vitest'

import { cockpitBaseline, loadCockpit, type CockpitClient } from './useCockpitData'
import { MOCK_COCKPIT } from './mock'

const empty: CockpitClient = {
  processes: async () => [],
  board: async () => ({ columns: [] }) as never,
  candidates: async () => [],
  jobs: async () => [],
  companies: async () => [],
  reportingOverview: async () => ({ dwell: [] }) as never,
  matchJob: async () => [],
}

const down: CockpitClient = {
  processes: () => Promise.reject(new Error('502')),
  board: () => Promise.reject(new Error('502')),
  candidates: () => Promise.reject(new Error('502')),
  jobs: () => Promise.reject(new Error('502')),
  companies: () => Promise.reject(new Error('502')),
  reportingOverview: () => Promise.reject(new Error('502')),
  matchJob: () => Promise.reject(new Error('502')),
}

const closingOf = (data: ReturnType<typeof cockpitBaseline>) =>
  data.slides.flatMap((s) => (s.panels ? Object.values(s.panels).flatMap((p) => p.closing) : []))

describe('a real workspace with nothing in it', () => {
  it('shows no demo processes, mandates, scores, deals, signals or actions', async () => {
    const { data, live } = await loadCockpit(empty, false)
    expect(data.processes).toEqual([])
    expect(data.mandates).toEqual([])
    expect(data.jobScores).toEqual([])
    expect(data.signals).toEqual([])
    expect(data.actions).toEqual([])
    expect(closingOf(data)).toEqual([])
    expect(live.unavailable).toBe(false)
  })

  it('says the processes could not be loaded instead of showing demo cards', async () => {
    const { data, live } = await loadCockpit(down, false)
    expect(data.processes).toEqual([])
    expect(data.mandates).toEqual([])
    expect(live.unavailable).toBe(true)
  })

  it('shows no demo money and no demo change count', async () => {
    const { data } = await loadCockpit(empty, false)
    expect(data.status.pendingChanges.value).toBe(0)
    const figures = data.slides.flatMap((s) =>
      s.panels
        ? Object.values(s.panels).flatMap((p) => [
            p.actual.value,
            p.potential.value,
            p.target.value,
            p.yearActual.value,
            p.yearTarget.value,
            p.pipelineTotal.value,
            p.pipelineWeighted.value,
          ])
        : [],
    )
    expect(figures.length).toBeGreaterThan(0)
    expect(figures.every((v) => v === 0)).toBe(true)
  })

  it('reports scoring as unavailable when matching fails, not as "no mandate"', async () => {
    const job = { id: 'j1', status: 'open' } as never
    const { live } = await loadCockpit(
      { ...empty, jobs: async () => [job], matchJob: () => Promise.reject(new Error('502')) },
      false,
    )
    expect(live.scoresUnavailable).toBe(true)
    const ok = await loadCockpit(empty, false)
    expect(ok.live.scoresUnavailable).toBe(false)
  })

  it('reports processes as unavailable when the tracker fails even if the board answers', async () => {
    const { live } = await loadCockpit(
      { ...empty, processes: () => Promise.reject(new Error('500')) },
      false,
    )
    expect(live.unavailable).toBe(true)
  })

  it('does not flash the demo book while loading', () => {
    const data = cockpitBaseline(false)
    expect(data.processes).toEqual([])
    expect(data.jobScores).toEqual([])
    expect(closingOf(data)).toEqual([])
  })
})

describe('the no-login demo build', () => {
  it('keeps the demo floor', async () => {
    const { data } = await loadCockpit(empty, true)
    expect(data.processes).toEqual(MOCK_COCKPIT.processes)
    expect(data.jobScores).toEqual(MOCK_COCKPIT.jobScores)
    expect(data.signals).toEqual(MOCK_COCKPIT.signals)
  })
})

// ELI-97: „Nächste beste Aktionen“ comes from the running processes.
describe('next best actions in a real workspace (ELI-97)', () => {
  it('lists the next step of each running process', async () => {
    const withProcess: CockpitClient = {
      ...empty,
      processes: async () =>
        [
          {
            job_id: 'j1', job_title: 'DevOps Lead', company_id: 'c1', company_name: 'FinTech', location: null,
            must_have_skills: [], salary_min: null, salary_max: null, salary_currency: null, status: 'open',
            candidates: [
              {
                application_id: 'a1', candidate_id: 'k1', candidate_name: 'Anna Beispiel', stage: 'interview',
                presented_at: null, next_appointment: null, note: null, assessment: null, salary_fit: null,
                step_order: ['vorgestellt', 'feedback-1'],
                steps: [
                  { step_key: 'vorgestellt', label: 'Vorgestellt', kind: 'milestone', scheduled_at: null,
                    done_at: '2026-11-10T09:00:00Z', outcome: 'positive', note: null },
                  { step_key: 'feedback-1', label: 'Feedback', kind: 'feedback', scheduled_at: null,
                    done_at: null, outcome: 'open', note: null },
                ],
              },
            ],
          },
        ] as never,
    }
    const { data } = await loadCockpit(withProcess, false)
    expect(data.actions.map((a) => a.title)).toEqual(['Anna Beispiel · DevOps Lead'])
    expect(data.actions[0].category).toBe('feedback')
  })
})
