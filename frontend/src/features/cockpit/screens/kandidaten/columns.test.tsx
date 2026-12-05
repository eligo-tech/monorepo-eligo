// ELI-109: the „Vollständig“ column (share of profile fields with any value)
// told a recruiter nothing — like the pool average removed in ELI-108.
// ELI-112: the remaining number was called „Beleg“, and nobody could say
// what 8 % vs 62 % meant. Same number, named „Profil vollständig“, with a
// small label saying it is measured over 13 characteristics.

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { setLang, t } from '@/i18n'

import { COLUMNS, CompletenessHeader, EvidenceCell, profileFieldLabels } from './KandidatenScreen'

describe('Kandidaten list columns (ELI-109, ELI-112)', () => {
  it('the last column is „Profil vollständig“, not „Beleg“', () => {
    // Translated once, when the module loads — either language.
    expect(['Profil vollständig', 'Profile complete']).toContain(COLUMNS[COLUMNS.length - 1])
    expect(COLUMNS).not.toContain('Beleg')
    expect(COLUMNS).not.toContain('evidence')
  })

  it('the header carries a small label: based on 13 characteristics, all named', () => {
    for (const lang of ['de', 'en'] as const) {
      setLang(lang)
      const html = renderToStaticMarkup(<CompletenessHeader label="x" />)
      expect(html).toContain(t('aus 13 Merkmalen'))
      const fields = profileFieldLabels()
      expect(fields).toHaveLength(13)
      for (const f of fields) expect(html).toContain(f)
    }
    setLang('de')
  })

  it('the cell shows the same percentage — and 0 % instead of „ohne Beleg“', () => {
    setLang('de')
    const html = renderToStaticMarkup(<EvidenceCell verification={62} />)
    const visible = html.replace(/title="[^"]*"/g, '')
    expect(visible).toContain('62%')
    expect(visible).not.toMatch(/Beleg|evidence/)
    expect(visible.match(/%/g)?.length).toBe(1)
    const zero = renderToStaticMarkup(<EvidenceCell verification={0} />).replace(/title="[^"]*"/g, '')
    expect(zero).toContain('0%')
    expect(zero).not.toMatch(/Beleg|evidence/)
  })
})
