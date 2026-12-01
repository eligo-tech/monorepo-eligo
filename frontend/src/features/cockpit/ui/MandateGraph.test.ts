import { beforeEach, describe, expect, it } from 'vitest'

import { setLang } from '@/i18n'

import { processStatus } from '../data/adapters'
import { MOCK_COCKPIT, PROCESS_STEPS } from '../data/mock'
import { fitMono, STATUS_LINE } from './MandateGraph'

/** The status shares the box with the score on the right. Mono is a fixed
 *  advance, so these are exact widths. */
describe.each(['de', 'en'] as const)('the candidate line (%s)', (lang) => {
  beforeEach(() => setLang(lang))

  it('holds every status a standard process can be in', () => {
    const base = MOCK_COCKPIT.processes[0]
    for (const step of PROCESS_STEPS) {
      for (const state of ['current', 'out'] as const) {
        for (const scheduledAt of [undefined, '2026-12-14T10:30:00']) {
          const status = processStatus({
            ...base,
            steps: [{ ...base.steps[0], key: step.key, label: step.label, state, scheduledAt }],
          })
          expect(fitMono(status, STATUS_LINE, 11)).toBe(status)
        }
      }
    }
  })

  it('cuts a longer line rather than running it under the score', () => {
    const long = 'Interviewtermin mit dem Fachbereich und der IT-Leitung am Hauptsitz'
    const cut = fitMono(long, STATUS_LINE, 11)
    expect(cut.endsWith('…')).toBe(true)
    expect(cut.length * 11 * 0.6).toBeLessThanOrEqual(STATUS_LINE)
  })

  it('keeps at least two characters, however little room there is', () => {
    expect(fitMono('Vorgestellt', 4, 11).length).toBe(2)
  })
})
