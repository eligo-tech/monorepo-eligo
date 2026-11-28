// "Nicht erreicht" (ELI-80): a note that says only that nobody answered.
//
// Two shapes reach the record: the note kind `na` ("NA (nicht erreicht)",
// written in the composer) and a call with the outcome `not_reached` (the
// Leads row's "Anruf loggen"; old `voicemail` rows mean the same, ELI-35).
// Neither needs words — the kind already says everything — so the history
// shows the outcome where there is no text, and the Wiedervorlage offered
// after it starts as "Erneut anrufen".

import { t } from '@/i18n'

import { callOutcomeLabel } from './callOutcomes'
import { textFromNote } from './followUps'

export interface NoteLike {
  interaction_type: string
  outcome?: string | null
  summary?: string | null
}

const NOT_REACHED_OUTCOMES = new Set(['not_reached', 'voicemail'])

export function isNotReached(note: Pick<NoteLike, 'interaction_type' | 'outcome'>): boolean {
  return note.interaction_type === 'na' || NOT_REACHED_OUTCOMES.has(note.outcome ?? '')
}

/** The to-do the follow-up offer starts with: the note's own text as
 *  before; after a not-reached note "Erneut anrufen", followed by whatever
 *  was written ("Erneut anrufen: Sekretariat: ab 14 Uhr"). */
export function followUpTextFor(note: NoteLike): string {
  const text = textFromNote(note.summary ?? '')
  if (!isNotReached(note)) return text
  return text ? textFromNote(`${t('Erneut anrufen')}: ${text}`) : t('Erneut anrufen')
}

/** What a history row prints. Never a blank line for a note saved without
 *  words: a call shows its outcome, a not-reached note "Nicht erreicht".
 *  `fallback` marks a line the recruiter did not write, to set it apart. */
export function noteDisplayText(note: NoteLike): { text: string; fallback: boolean } {
  const text = (note.summary ?? '').trim()
  if (text) return { text: note.summary ?? '', fallback: false }
  if (note.outcome) return { text: callOutcomeLabel(note.outcome), fallback: true }
  if (isNotReached(note)) return { text: t('Nicht erreicht'), fallback: true }
  return { text: '', fallback: false }
}
