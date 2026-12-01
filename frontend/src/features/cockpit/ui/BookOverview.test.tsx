// ELI-84, second half: T meant the Überblick ("Mandate und ihre Kandidaten"),
// not the list under it. Candidates stand beside their mandate, always
// visible, one line each, with the same status sentence as the list.

import { beforeEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { setLang } from '@/i18n'

import { processStatus } from '../data/adapters'
import { MOCK_COCKPIT } from '../data/mock'
import type { Mandate, ProcessCard } from '../data/types'
import { BookOverview, byFit, rankMandates } from './BookOverview'
import { MandateGraph } from './MandateGraph'

const base = MOCK_COCKPIT.processes[0]

function card(id: string, fit: number | null, over: Partial<ProcessCard> = {}): ProcessCard {
  return {
    ...base,
    id,
    candidateId: `cand-${id}`,
    candidateName: `Person ${id}`,
    assessment: fit === null ? undefined : ({ fitScore: fit } as ProcessCard['assessment']),
    ...over,
  }
}

function mandate(id: string, cards: ProcessCard[], over: Partial<Mandate> = {}): Mandate {
  return { id, ref: `#A-${id}`, title: `Mandat ${id}`, client: `Firma ${id}`, cards, ...over } as Mandate
}

const html = (mandates: Mandate[], onOpen?: (id: string) => void) =>
  renderToStaticMarkup(<BookOverview mandates={mandates} onOpenMandate={onOpen} />)

/** Interview booked for 14.12.2026 — the sentence the list shows. */
const BOOKED = card('b', 8, {
  steps: [
    { ...base.steps[0], key: 'interview', label: 'Interview', state: 'current', scheduledAt: '2026-12-14T10:30:00' },
  ],
})

beforeEach(() => setLang('de'))

describe('ordering', () => {
  it('puts the best fit first and the unassessed last', () => {
    expect(byFit([card('x', null), card('lo', 0), card('hi', 9)]).map((c) => c.id)).toEqual(['hi', 'lo', 'x'])
  })

  it('ranks mandates by their best candidate, then by how many are waiting', () => {
    const ranked = rankMandates([
      mandate('one', [card('1', null)]),
      mandate('two', [card('2', null), card('3', null)]),
      mandate('fit', [card('4', 5)]),
    ])
    expect(ranked.map((m) => m.id)).toEqual(['fit', 'two', 'one'])
  })
})

describe('the overview', () => {
  it('shows candidates without a click, each linked to their record', () => {
    const out = html([mandate('m', [card('a', 7), card('c', null)])])
    expect(out).toContain('href="#kandidaten/cand-a"')
    expect(out).toContain('href="#kandidaten/cand-c"')
    expect(out).toContain('7/10')
    expect(out).toContain('—')
  })

  it('states the status exactly as the list does', () => {
    const out = html([mandate('m', [BOOKED])])
    expect(processStatus(BOOKED)).toContain('14.12.2026')
    expect(out).toContain(processStatus(BOOKED))
  })

  it('shows three candidates, then how many more', () => {
    const cards = [9, 8, 7, 6, 5].map((fit) => card(`n${fit}`, fit))
    const out = html([mandate('m', cards)])
    expect(out).toContain('Person n7')
    expect(out).not.toContain('Person n6')
    expect(out).toContain('+ 2 weitere')
    expect(out).toContain('aria-expanded="false"')
  })

  it('offers no toggle when all fit', () => {
    expect(html([mandate('m', [card('a', 1), card('b', 2), card('c', 3)])])).not.toContain('weitere')
  })

  it('never cuts a title or client in the data', () => {
    const title = 'IT-Administrator produktionsnahe IT / OT mit Schwerpunkt Netzwerk (m/w/d)'
    const client = 'Kassenärztliche Vereinigung Baden-Württemberg Körperschaft'
    const out = html([mandate('m', [card('a', 1)], { title, client })])
    expect(out).toContain(title)
    expect(out).toContain(client)
  })

  it('opens the mandate from a real button, and only when it can', () => {
    expect(html([mandate('m', [card('a', 1)])], () => undefined)).toContain('<button')
    expect(html([mandate('m', [card('a', 1)])])).not.toContain('<button')
  })

  it('links nothing for a candidate without a record', () => {
    expect(html([mandate('m', [card('a', 1, { candidateId: undefined })])])).not.toContain('href=')
  })

  it('speaks English', () => {
    setLang('en')
    expect(html([mandate('m', [1, 2, 3, 4].map((n) => card(`${n}`, n)))])).toContain('+ 1 more')
  })
})

describe('the per-mandate graph', () => {
  it('states the same status, uncut', () => {
    const out = renderToStaticMarkup(<MandateGraph mandate={mandate('m', [BOOKED])} />)
    expect(out).toContain(processStatus(BOOKED))
  })
})
