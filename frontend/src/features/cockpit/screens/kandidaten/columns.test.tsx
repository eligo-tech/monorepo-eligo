// ELI-109: the „Vollständig“ column (share of profile fields with any value)
// told a recruiter nothing — like the pool average removed in ELI-108. The
// last column now carries only the evidence mark.

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { setLang, t } from '@/i18n'

import { COLUMNS, EvidenceCell } from './KandidatenScreen'

describe('Kandidaten list columns (ELI-109)', () => {
  it('has no completeness column; the last one is the evidence', () => {
    // Translated once, when the module loads — either language.
    expect(COLUMNS).not.toContain('Vollständig')
    expect(COLUMNS).not.toContain('Complete')
    expect(['Beleg', 'evidence']).toContain(COLUMNS[COLUMNS.length - 1])
  })

  it('the cell shows the evidence and no completeness percentage', () => {
    setLang('de')
    const checked = renderToStaticMarkup(<EvidenceCell verification={40} />)
    expect(checked).toContain('40% ' + t('Beleg'))
    // No completeness bar and no second percentage in the visible text.
    expect(checked).not.toContain('width:')
    const visible = checked.replace(/title="[^"]*"/g, '')
    expect(visible.match(/%/g)?.length).toBe(1)
    expect(renderToStaticMarkup(<EvidenceCell verification={0} />)).toContain(t('ohne Beleg'))
  })
})
