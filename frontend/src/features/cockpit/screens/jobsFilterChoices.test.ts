import { describe, expect, it } from 'vitest'

import { readRemembered } from '@/hooks/useRemembered'
import { isCreatorChoice, isStatusChoice } from './JobsScreen'

// ELI-83: the Mandate list opens on "Aktiv" and remembers the last chip. A
// value stored by an older build ("open", "closed") is no longer a chip and
// must not leave the list filtered on a status nothing has.

const store = (entries: Record<string, string>) => ({
  getItem: (key: string) => (key in entries ? entries[key] : null),
})

describe('Mandate list preselection (ELI-83)', () => {
  it('opens on Aktiv when nothing is remembered', () => {
    expect(readRemembered(store({}), 's', 'active', isStatusChoice)).toBe('active')
  })

  it('keeps Alle, Lead, Aktiv and Inaktiv', () => {
    for (const v of ['', 'lead', 'active', 'inactive']) {
      expect(readRemembered(store({ s: v }), 's', 'active', isStatusChoice)).toBe(v)
    }
  })

  it('drops a retired or unknown status', () => {
    expect(readRemembered(store({ s: 'closed' }), 's', 'active', isStatusChoice)).toBe('active')
    expect(readRemembered(store({ s: 'Aktiv' }), 's', 'active', isStatusChoice)).toBe('active')
  })

  it('a remembered creator is Alle, Ich or an account id', () => {
    expect(isCreatorChoice('')).toBe(true)
    expect(isCreatorChoice('me')).toBe(true)
    expect(isCreatorChoice('user_2abcDEF')).toBe(true)
    expect(isCreatorChoice('x'.repeat(81))).toBe(false)
    expect(isCreatorChoice('two words')).toBe(false)
  })
})
