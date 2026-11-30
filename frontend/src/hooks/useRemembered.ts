import { useEffect, useState } from 'react'

/** A boolean the browser remembers — a closed panel stays closed.
 *
 *  Lifted out of `MandateDrawer`, which had it first, when the process cards
 *  needed the same thing: a collapse that forgets itself on reload is a
 *  collapse you stop using.
 *
 *  Storage can throw in a private window, so the DEFAULT survives that rather
 *  than the screen.
 */
export function useRemembered(key: string, fallback: boolean) {
  const [value, setValue] = useState<boolean>(() => {
    try {
      const stored = localStorage.getItem(key)
      return stored === null ? fallback : stored === 'true'
    } catch {
      return fallback
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(key, String(value))
    } catch {
      /* private window — the choice simply does not persist */
    }
  }, [key, value])
  return [value, setValue] as const
}

/** The stored choice under `key`, or `fallback` when nothing is stored, the
 *  stored value is no longer a valid option (`isValid`), or storage cannot be
 *  read. Pure over its `storage`, so the decision is testable without a DOM. */
export function readRemembered(
  storage: Pick<Storage, 'getItem'>,
  key: string,
  fallback: string,
  isValid?: (value: string) => boolean,
): string {
  try {
    const stored = storage.getItem(key)
    if (stored === null) return fallback
    return !isValid || isValid(stored) ? stored : fallback
  } catch {
    return fallback
  }
}

/** A string choice the browser remembers — a list filter (ELI-83: "Das
 *  System soll sich die Vorauswahl merken"). Per browser, per `key`; a stored
 *  value that `isValid` rejects falls back to `fallback`. `''` is a value
 *  like any other ("Alle"), not "nothing stored". */
export function useRememberedChoice(
  key: string,
  fallback: string,
  isValid?: (value: string) => boolean,
) {
  const [value, setValue] = useState<string>(() => {
    let storage: Storage | null = null
    try {
      storage = localStorage
    } catch {
      /* private window */
    }
    return storage ? readRemembered(storage, key, fallback, isValid) : fallback
  })
  useEffect(() => {
    try {
      localStorage.setItem(key, value)
    } catch {
      /* private window — the choice simply does not persist */
    }
  }, [key, value])
  return [value, setValue] as const
}
