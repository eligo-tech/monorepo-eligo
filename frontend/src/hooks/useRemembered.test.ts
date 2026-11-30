import { describe, expect, it } from 'vitest'

import { readRemembered } from './useRemembered'

// ELI-83: "Das System soll sich die Vorauswahl merken." A remembered choice
// must survive a reload — and fall back safely when what was stored is no
// longer a choice (a status renamed, a filter value from an older build),
// or when storage cannot be read at all (a private window).

const store = (entries: Record<string, string>) => ({
  getItem: (key: string) => (key in entries ? entries[key] : null),
})

const STATUS = ['', 'lead', 'active', 'inactive']
const valid = (v: string) => STATUS.includes(v)

describe('readRemembered', () => {
  it('returns the fallback when nothing is stored', () => {
    expect(readRemembered(store({}), 'k', 'active', valid)).toBe('active')
  })

  it('returns the stored choice when it is still valid — including "Alle"', () => {
    expect(readRemembered(store({ k: 'inactive' }), 'k', 'active', valid)).toBe('inactive')
    expect(readRemembered(store({ k: '' }), 'k', 'active', valid)).toBe('')
  })

  it('falls back when the stored value is no longer an option', () => {
    expect(readRemembered(store({ k: 'closed' }), 'k', 'active', valid)).toBe('active')
  })

  it('accepts any stored value when no check is given', () => {
    expect(readRemembered(store({ k: 'user_jonas' }), 'k', '')).toBe('user_jonas')
  })

  it('falls back when storage throws', () => {
    const broken = {
      getItem: (): string | null => {
        throw new Error('SecurityError')
      },
    }
    expect(readRemembered(broken, 'k', 'active', valid)).toBe('active')
  })
})
