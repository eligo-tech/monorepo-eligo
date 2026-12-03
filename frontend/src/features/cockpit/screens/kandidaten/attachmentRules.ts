// Which attachments the server can read for proposals, and when an upload is
// read straight away. Kept pure so the rule is tested, not eyeballed.

import type { DocumentKind } from '@/api/types'

/** The kinds `POST /documents/{id}/read` accepts. */
export type ReadableKind = 'zeugnis' | 'zertifikat' | 'coversheet'

export function isReadable(kind: DocumentKind): kind is ReadableKind {
  return kind === 'zeugnis' || kind === 'zertifikat' || kind === 'coversheet'
}

/** A Zeugnis or Zertifikat is read right after it is uploaded — unless it is
 *  a photo: there is no text layer, the server would refuse it, and the
 *  recruiter is better served by "stored, enter by hand" than by an error. */
/** The server's cap on a pasted transcript (`MAX_TRANSCRIPT_CHARS`, ELI-86). */
export const MAX_TRANSCRIPT_CHARS = 200_000

/** Pasted transcript text as it is sent: trimmed — or null when there is
 *  nothing to read (empty, only whitespace) or it is past the server's cap. */
export function pastedTranscript(text: string): string | null {
  const trimmed = text.trim()
  if (!trimmed || trimmed.length > MAX_TRANSCRIPT_CHARS) return null
  return trimmed
}

/** The reader was given only the start of a long transcript: the rest is
 *  stored but unread, and the recruiter must be told so. */
export function unreadTail(result: { text_chars: number; read_chars?: number | null }): boolean {
  return result.read_chars != null && result.read_chars < result.text_chars
}

export function readsAfterUpload(kind: DocumentKind, contentType: string): boolean {
  return isReadable(kind) && !contentType.startsWith('image/')
}
