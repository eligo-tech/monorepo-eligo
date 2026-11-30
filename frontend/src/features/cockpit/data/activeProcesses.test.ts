import { describe, expect, it } from 'vitest'

import { activeMandates, isActiveCard } from './adapters'
import type { Mandate, ProcessCard, ProcessStep } from './types'

// ELI-83: "In allen Ansichten sollen die aktiven Prozesse angezeigt werden."
// The cockpit's "Laufende Prozesse" listed every application — on finished
// mandates, on leads, and candidates already turned down. By default it shows
// only processes that are still running: on a live mandate, not rejected.

const step = (state: ProcessStep['state']): ProcessStep => ({ key: 'cv', label: 'CV', state }) as unknown as ProcessStep

const card = (id: string, ...states: ProcessStep['state'][]): ProcessCard =>
  ({ id, role: 'Rolle', client: 'Firma', mandateRef: 'm', steps: states.map(step), progress: { value: 0 } }) as unknown as ProcessCard

const mandate = (id: string, status: string | null, cards: ProcessCard[]): Mandate =>
  ({ id, ref: id, title: id, client: 'Firma', location: null, mustHave: [], salaryMin: null, salaryMax: null, salaryCurrency: null, status, cards }) as Mandate

describe('active processes (ELI-83)', () => {
  it('a rejected process is not active', () => {
    expect(isActiveCard(card('a', 'done', 'current'))).toBe(true)
    expect(isActiveCard(card('b', 'done', 'out'))).toBe(false)
  })

  it('keeps live mandates and drops inactive ones and leads', () => {
    const got = activeMandates([
      mandate('live', 'active', [card('1', 'current')]),
      mandate('legacy', 'open', [card('2', 'current')]),
      mandate('done', 'inactive', [card('3', 'current')]),
      mandate('old', 'closed', [card('4', 'current')]),
      mandate('lead', 'lead', [card('5', 'current')]),
    ])
    expect(got.map((m) => m.id)).toEqual(['live', 'legacy'])
  })

  it('drops rejected processes, and a mandate left with nobody running', () => {
    const got = activeMandates([
      mandate('mixed', 'active', [card('1', 'current'), card('2', 'out')]),
      mandate('all-out', 'active', [card('3', 'out')]),
    ])
    expect(got.map((m) => [m.id, m.cards.map((c) => c.id)])).toEqual([['mixed', ['1']]])
  })

  it('a demo mandate without a status counts as live', () => {
    expect(activeMandates([mandate('demo', null, [card('1', 'current')])])).toHaveLength(1)
  })

  it('a shortlist the recruiter picked keeps its mandates, minus the rejected', () => {
    const got = activeMandates(
      [mandate('done', 'inactive', [card('1', 'current'), card('2', 'out')])],
      { anyJobStatus: true },
    )
    expect(got.map((m) => [m.id, m.cards.map((c) => c.id)])).toEqual([['done', ['1']]])
  })

  it('does not change the mandates it was given', () => {
    const input = [mandate('mixed', 'active', [card('1', 'current'), card('2', 'out')])]
    activeMandates(input)
    expect(input[0].cards).toHaveLength(2)
  })
})
