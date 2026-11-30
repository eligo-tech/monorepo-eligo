// ELI-84: "Laufende Prozesse … braucht durch die Darstellung viel Platz nach
// oben und unten." In the overview every process is one folded row by
// default — name, mandate, the status sentence — and the full card with its
// stepper opens on click. The per-mandate view keeps the open card: there
// the card IS the content.

import { beforeEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { setLang } from '@/i18n'

import { processStatus } from '../data/adapters'
import { MOCK_COCKPIT } from '../data/mock'
import { ProcessCardPanel } from './ProcessCardPanel'

const card = MOCK_COCKPIT.processes[0]
// A step label only the stepper renders.
const STEPPER_ONLY = card.steps.find((s) => s.key === 'vorbereitung')!.label

describe('process card in the overview (compact)', () => {
  beforeEach(() => setLang('de'))

  it('is folded by default into one row with the status sentence', () => {
    const html = renderToStaticMarkup(<ProcessCardPanel card={card} compact />)
    expect(html).toContain(card.candidateName)
    expect(html).toContain(card.client)
    expect(html).toContain(processStatus(card))
    expect(html).toContain('aria-expanded="false"')
    expect(html).not.toContain(STEPPER_ONLY)
  })

  it('stays open by default where it is not compact (per-mandate view)', () => {
    const html = renderToStaticMarkup(<ProcessCardPanel card={card} />)
    expect(html).toContain('aria-expanded="true"')
    expect(html).toContain(STEPPER_ONLY)
    // The open card states the status too.
    expect(html).toContain(processStatus(card))
  })
})
