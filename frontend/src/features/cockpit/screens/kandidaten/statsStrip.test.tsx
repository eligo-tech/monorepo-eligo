// ELI-108: „Ø Vollständigkeit 80 %“ above the pool told a recruiter nothing
// ("what means Ø completeness 80%, remove that"). The per-candidate
// „Vollständig“ column stays; the pool average is gone.

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { setLang, t } from '@/i18n'

import { PoolStats } from './KandidatenScreen'

describe('Kandidaten stats strip (ELI-108)', () => {
  it('shows no pool-average completeness, in either language', () => {
    for (const lang of ['de', 'en'] as const) {
      setLang(lang)
      const html = renderToStaticMarkup(
        <PoolStats all={[1, 2]} rows={[1]} truncated={false} poolTotal={2} byRelevance={false} withEvidence={1} />,
      )
      // ELI-110: „9037 Technologien“ counted aiFind's keyword lists — zero value.
      expect(html).not.toContain(t('Technologien'))
      expect(html).toContain(t('mit Profil über 0 %'))
      expect(html).not.toMatch(/Beleg|evidence/)
      expect(html).not.toMatch(/Vollständigkeit|completeness/)
    }
    setLang('de')
  })
})
