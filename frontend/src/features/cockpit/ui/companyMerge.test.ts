import { describe, expect, it } from 'vitest'

import type { CompanyMergePreviewDTO, CompanyOverviewRowDTO } from '@/api/types'
import { agencyView, mergeLines, mergeTargets } from './companyMerge'

const preview = (over: Partial<CompanyMergePreviewDTO> = {}): CompanyMergePreviewDTO => ({
  source: { id: 'a', name: 'Siemens SBK', location: 'München' },
  target: { id: 'b', name: 'SBK', location: 'München' },
  managers: 1,
  leads: 2,
  mandates: 0,
  market_links: 1,
  notes: 3,
  follow_ups: 0,
  fills: [],
  status_carried: false,
  same_names: [],
  ...over,
})

describe('mergeLines', () => {
  it('lists what moves and leaves out what is zero', () => {
    expect(mergeLines(preview())).toEqual([
      'Managers: 1',
      'Leads: 2',
      'Market links: 1',
      'Notes: 3 (stay with the person)',
    ])
  })

  it('names the fields filled and a carried status', () => {
    const lines = mergeLines(preview({ managers: 0, leads: 0, market_links: 0, notes: 0, fills: ['industry', 'framework_contract'], status_carried: true }))
    expect(lines).toEqual(['Fills in missing details: Industry, Framework agreement', 'Takes over the lead/client status'])
  })
})

describe('mergeTargets', () => {
  it('never offers the company itself', () => {
    const rows = [{ id: 'a' }, { id: 'b' }] as CompanyOverviewRowDTO[]
    expect(mergeTargets(rows, 'a').map((r) => r.id)).toEqual(['b'])
  })
})

describe('agencyView', () => {
  it('follows Markt without a correction', () => {
    expect(agencyView({ markt: true, override: null })).toEqual({ isAgency: true, corrected: false, next: false })
    expect(agencyView(null)).toEqual({ isAgency: false, corrected: false, next: true })
  })

  it('a correction wins over Markt', () => {
    expect(agencyView({ markt: true, override: false })).toEqual({ isAgency: false, corrected: true, next: true })
    expect(agencyView({ markt: false, override: true })).toEqual({ isAgency: true, corrected: true, next: false })
  })
})
