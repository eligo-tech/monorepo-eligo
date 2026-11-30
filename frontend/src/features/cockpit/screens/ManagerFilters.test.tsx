import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { t } from '@/i18n'

import {
  EMPTY_MANAGER_FILTERS,
  ManagerFilterBar,
  activeFilterCount,
  managerFilterParams,
} from './ManagerFilters'

// ELI-67: Kontakt · Bereich · Bundesland — exact filters the server applies.

const TODAY = new Date(2026, 10, 30) // 30 Nov 2026, local time

describe('managerFilterParams (ELI-67)', () => {
  it('sends nothing for the empty filter', () => {
    expect(managerFilterParams(EMPTY_MANAGER_FILTERS, TODAY).toString()).toBe('')
  })

  it('maps Mit / Ohne Kontakt to contacted', () => {
    expect(managerFilterParams({ ...EMPTY_MANAGER_FILTERS, contact: 'with' }, TODAY).get('contacted')).toBe('with')
    expect(managerFilterParams({ ...EMPTY_MANAGER_FILTERS, contact: 'none' }, TODAY).get('contacted')).toBe('none')
  })

  it('turns "Kein Kontakt seit 6 Monaten" into a calendar date six months back', () => {
    const p = managerFilterParams({ ...EMPTY_MANAGER_FILTERS, contact: 'since6' }, TODAY)
    expect(p.get('no_contact_since')).toBe('2026-05-30')
    expect(p.get('contacted')).toBeNull()
    expect(managerFilterParams({ ...EMPTY_MANAGER_FILTERS, contact: 'since3' }, TODAY).get('no_contact_since')).toBe('2026-08-30')
    expect(managerFilterParams({ ...EMPTY_MANAGER_FILTERS, contact: 'since12' }, TODAY).get('no_contact_since')).toBe('2025-11-30')
  })

  it('clamps to the month end (31 May − 3 months is 28 Feb, not 3 March)', () => {
    const p = managerFilterParams({ ...EMPTY_MANAGER_FILTERS, contact: 'since3' }, new Date(2026, 4, 31))
    expect(p.get('no_contact_since')).toBe('2026-02-28')
  })

  it('sends the area text trimmed, the chip and the Land', () => {
    const p = managerFilterParams({ contact: '', area: '  Einkauf ', areaGroup: 'it', land: 'BY' }, TODAY)
    expect(p.get('area')).toBe('Einkauf')
    expect(p.get('area_group')).toBe('it')
    expect(p.get('land')).toBe('BY')
  })

  it('counts the active filters', () => {
    expect(activeFilterCount(EMPTY_MANAGER_FILTERS)).toBe(0)
    expect(activeFilterCount({ contact: 'since6', area: ' ', areaGroup: 'hr', land: 'BY' })).toBe(3)
  })
})

describe('ManagerFilterBar (ELI-67)', () => {
  const render = (value = EMPTY_MANAGER_FILTERS, landUnknown: number | null = null) =>
    renderToStaticMarkup(<ManagerFilterBar value={value} onChange={() => {}} landUnknown={landUnknown} />)

  it('offers every contact choice, the area chips and the Länder', () => {
    const html = render()
    for (const label of ['Alle', 'Mit Kontakt', 'Ohne Kontakt', 'Kein Kontakt seit 3 Monaten', 'Kein Kontakt seit 6 Monaten', 'Kein Kontakt seit 12 Monaten'])
      expect(html).toContain(t(label))
    for (const chip of ['IT', 'HR', 'Vertrieb', 'Finanzen', 'Einkauf']) expect(html).toContain(`>${t(chip)}<`)
    expect(html).toContain('Bayern')
    expect(html).toContain('Nordrhein-Westfalen')
    expect(html).toContain(t('Österreich'))
  })

  it('marks the chosen contact choice and chip as pressed', () => {
    const html = render({ ...EMPTY_MANAGER_FILTERS, contact: 'since6', areaGroup: 'hr' })
    const pressed = html.split('<button').filter((b) => b.includes('aria-pressed="true"'))
    expect(pressed).toHaveLength(2)
    expect(pressed[0]).toContain(t('Kein Kontakt seit 6 Monaten'))
    expect(pressed[1]).toContain(t('HR'))
  })

  it('says how many a Land filter could not place, and offers a reset', () => {
    const html = render({ ...EMPTY_MANAGER_FILTERS, land: 'BY' }, 4)
    expect(html).toContain(t('{n} ohne PLZ nicht zugeordnet', { n: '4' }))
    expect(html).toContain(t('Filter zurücksetzen'))
  })

  it('shows no reset and no PLZ note while nothing is filtered', () => {
    const html = render(EMPTY_MANAGER_FILTERS, 4)
    expect(html).not.toContain(t('Filter zurücksetzen'))
    expect(html).not.toContain(t('{n} ohne PLZ nicht zugeordnet', { n: '4' }))
  })
})
