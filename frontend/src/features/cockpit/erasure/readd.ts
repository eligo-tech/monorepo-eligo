// Adding someone back who asked to be erased (GDPR Art. 17).
//
// Every screen that creates or edits a person wraps its call in
// `withReaddConfirm`. The first attempt goes out without the override; if the
// server answers "this person asked to be erased on <date>", the recruiter is
// asked whether they came back of their own accord. Yes retries with the
// override (the server lifts only the e-mail block and logs who did it); no
// throws an error the screen shows like any other.
//
// One dialog for the whole app, mounted once by <ReaddHost/> — not one per
// form, which is how eight forms would end up saying eight different things.

import { t } from '@/i18n'

import { refusal, suppressedOn } from './erasureView'

type Ask = (requestedOn: string) => Promise<boolean>

let asker: Ask | null = null

/** Called by <ReaddHost/>. Returns the unregister function. */
export function registerReaddAsker(fn: Ask): () => void {
  asker = fn
  return () => {
    if (asker === fn) asker = null
  }
}

/** Ask directly — for a screen that already knows (the CV preview flags the
 *  address) and should ask BEFORE writing anything. No dialog means no. */
export function askReadd(requestedOn: string): Promise<boolean> {
  return asker ? asker(requestedOn) : Promise.resolve(false)
}

export class ReaddDeclined extends Error {
  constructor() {
    super(t('Nicht angelegt: Diese Person hat die Löschung ihrer Daten verlangt.'))
    this.name = new.target.name
  }
}

/** ELI-72: the person was deleted ("Kandidat löschen") and waits for the
 *  180-day erasure. No dialog and no override — a second record would outlive
 *  the first. A ReaddDeclined, so every screen shows its message as is. */
export class ArchivedPerson extends ReaddDeclined {
  constructor() {
    super()
    this.message = t('Nicht angelegt: Diese Person wurde gelöscht und wird endgültig entfernt.')
  }
}

export async function withReaddConfirm<T>(run: (override: boolean) => Promise<T>): Promise<T> {
  try {
    return await run(false)
  } catch (e) {
    if (refusal(e)?.code === 'archived') throw new ArchivedPerson()
    const on = suppressedOn(e)
    if (!on) throw e
    // No dialog mounted means nobody can answer — that is a "no", never a yes.
    const yes = asker ? await asker(on) : false
    if (!yes) throw new ReaddDeclined()
    return run(true)
  }
}
