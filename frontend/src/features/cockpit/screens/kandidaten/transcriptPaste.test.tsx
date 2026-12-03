import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { api } from '@/api/client'
import { t } from '@/i18n'

import { AttachmentsPanel } from './AttachmentsPanel'
import { MAX_TRANSCRIPT_CHARS, pastedTranscript, unreadTail } from './attachmentRules'

// ELI-86: a transcript is usually TEXT — pasted, not uploaded as a file.

afterEach(() => vi.unstubAllGlobals())

async function sentForm(source: File | string): Promise<FormData> {
  const fetchMock = vi.fn(async () =>
    new Response(
      JSON.stringify({ document_name: 'x', fields: [], review_items: [], notes: [], candidate_id: 'c1', text_chars: 1 }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ),
  )
  vi.stubGlobal('fetch', fetchMock)
  await api.extractTranscript('c1', source)
  const init = (fetchMock.mock.calls[0] as unknown[])[1] as RequestInit
  return init.body as FormData
}

describe('pasting a transcript (ELI-86)', () => {
  it('pasted text is sent as the `text` field, umlauts intact, no file', async () => {
    const body = await sentForm('Kandidat: Kündigungsfrist drei Monate, Gehalt größer 90.000')
    expect(body.get('text')).toBe('Kandidat: Kündigungsfrist drei Monate, Gehalt größer 90.000')
    expect(body.get('candidate_id')).toBe('c1')
    expect(body.has('file')).toBe(false)
  })

  it('a file is still sent as a file', async () => {
    const body = await sentForm(new File(['Hallo'], 'gespraech.pdf', { type: 'application/pdf' }))
    expect(body.get('file')).toBeInstanceOf(File)
    expect(body.has('text')).toBe(false)
  })

  it('empty or whitespace-only text is not sent', () => {
    expect(pastedTranscript('')).toBeNull()
    expect(pastedTranscript('  \n\t ')).toBeNull()
    expect(pastedTranscript('  Kandidat: ja \n')).toBe('Kandidat: ja')
  })

  it('text over the limit is not sent', () => {
    expect(pastedTranscript('a'.repeat(MAX_TRANSCRIPT_CHARS))).not.toBeNull()
    expect(pastedTranscript('a'.repeat(MAX_TRANSCRIPT_CHARS + 1))).toBeNull()
  })

  it('says when only the beginning of a long transcript was read', () => {
    expect(unreadTail({ text_chars: 20_000, read_chars: 16_000 })).toBe(true)
    expect(unreadTail({ text_chars: 900, read_chars: 900 })).toBe(false)
    expect(unreadTail({ text_chars: 900 })).toBe(false)
  })

  it('the panel offers a paste field first, and a file upload beside it', () => {
    const html = renderToStaticMarkup(<AttachmentsPanel candidateId="c1" />)
    expect(html).toContain(`aria-label="${t('Transkript einfügen')}"`)
    expect(html).toContain(t('Transkript auswerten'))
    expect(html).toContain(t('Datei wählen (PDF, TXT)'))
    // The paste field comes before the file button.
    expect(html.indexOf(t('Transkript einfügen'))).toBeLessThan(html.indexOf(t('Datei wählen (PDF, TXT)')))
  })
})
