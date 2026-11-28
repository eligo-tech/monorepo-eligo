import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { t } from '@/i18n'
import { EN as en } from '@/i18n/en'

import { canSaveNote, composeEntry } from './InteractionComposer'
import { followUpTextFor, isNotReached, noteDisplayText } from './notReached'

// ELI-80: „Bei Notiz ‚nicht erreicht‘ soll keine weitere Eingabe erforderlich
// sein. In Wiedervorlage kann ‚Erneut anrufen‘ vorausgefüllt sein.“
// Mirrors backend/tests/test_not_reached_eli80.py.

const DAY = '2026-11-20'

describe('ELI-80 a not-reached note needs no text', () => {
  it('saves "NA (nicht erreicht)" with an empty text field', () => {
    expect(canSaveNote('', '', 'na', null, DAY)).toBe(true)
    expect(canSaveNote('   ', '', 'na', null, DAY)).toBe(true)
    expect(composeEntry('na', '', DAY, '10:00').summary).toBe('')
  })

  it('still needs a complete date', () => {
    expect(canSaveNote('', '', 'na', null, 'tt.11.2026')).toBe(false)
  })

  it('every other kind still needs words', () => {
    for (const kind of ['note', 'business_call', 'client_call', 'meeting', 'message', 'conversation']) {
      expect(canSaveNote('', '', kind, null, DAY)).toBe(false)
    }
  })
})

describe('ELI-80 which notes are "nicht erreicht"', () => {
  it('the NA kind and a call whose outcome is not reached (or the old Mailbox)', () => {
    expect(isNotReached({ interaction_type: 'na' })).toBe(true)
    expect(isNotReached({ interaction_type: 'business_call', outcome: 'not_reached' })).toBe(true)
    expect(isNotReached({ interaction_type: 'business_call', outcome: 'voicemail' })).toBe(true)
    expect(isNotReached({ interaction_type: 'business_call', outcome: 'call_back' })).toBe(false)
    expect(isNotReached({ interaction_type: 'note' })).toBe(false)
  })
})

describe('ELI-80 the Wiedervorlage after a not-reached note', () => {
  it('is prefilled with "Erneut anrufen"', () => {
    expect(followUpTextFor({ interaction_type: 'na', summary: '' })).toBe(t('Erneut anrufen'))
    expect(followUpTextFor({ interaction_type: 'na', summary: null })).toBe(t('Erneut anrufen'))
    expect(followUpTextFor({ interaction_type: 'business_call', outcome: 'not_reached', summary: '' })).toBe(
      t('Erneut anrufen'),
    )
  })

  it('keeps what the recruiter did write', () => {
    expect(followUpTextFor({ interaction_type: 'na', summary: 'Sekretariat: ab 14 Uhr' })).toBe(
      `${t('Erneut anrufen')}: Sekretariat: ab 14 Uhr`,
    )
  })

  it('any other note is still the to-do as before', () => {
    expect(followUpTextFor({ interaction_type: 'note', summary: 'Angebot schicken' })).toBe('Angebot schicken')
    expect(followUpTextFor({ interaction_type: 'business_call', outcome: 'call_back', summary: '' })).toBe('')
  })
})

describe('ELI-80 history never shows a blank line', () => {
  it('an empty not-reached note reads "Nicht erreicht"', () => {
    expect(noteDisplayText({ interaction_type: 'na', summary: '' })).toEqual({ text: t('Nicht erreicht'), fallback: true })
    expect(noteDisplayText({ interaction_type: 'business_call', outcome: 'not_reached', summary: null })).toEqual({
      text: t('Nicht erreicht'),
      fallback: true,
    })
  })

  it('an empty call shows its outcome', () => {
    expect(noteDisplayText({ interaction_type: 'business_call', outcome: 'call_back', summary: '' })).toEqual({
      text: t('Rückruf vereinbart'),
      fallback: true,
    })
  })

  it('a note with words shows the words', () => {
    expect(noteDisplayText({ interaction_type: 'na', summary: 'Mailbox voll' })).toEqual({
      text: 'Mailbox voll',
      fallback: false,
    })
    expect(noteDisplayText({ interaction_type: 'note', summary: '' })).toEqual({ text: '', fallback: false })
  })

  it('has an English text', () => {
    expect(en['Erneut anrufen']).toBe('Call again')
    expect(renderToStaticMarkup(<span>{t('Erneut anrufen')}</span>)).toMatch(/Erneut anrufen|Call again/)
  })
})
