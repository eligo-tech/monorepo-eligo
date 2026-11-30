import { describe, expect, it, vi } from 'vitest'

import { saveAndAssign } from './CvUploadModal'

// ELI-82: a CV uploaded on a mandate is saved AND assigned to it. Two
// writes, and the second failing must not look like the first failing.

const saved = (candidate_id: string | null) => () => Promise.resolve({ candidate_id })

describe('saveAndAssign', () => {
  it('assigns the new candidate to the mandate it was uploaded on', async () => {
    const assign = vi.fn().mockResolvedValue({ id: 'a1' })
    const out = await saveAndAssign(saved('c1'), assign, 'j1')
    expect(assign).toHaveBeenCalledWith('c1', 'j1')
    expect(out).toEqual({ candidateId: 'c1', assigned: true })
  })

  it('assigns nothing outside a mandate', async () => {
    const assign = vi.fn()
    const out = await saveAndAssign(saved('c1'), assign)
    expect(assign).not.toHaveBeenCalled()
    expect(out).toEqual({ candidateId: 'c1', assigned: null })
  })

  it('reports a failed assignment instead of throwing — the candidate exists', async () => {
    const assign = vi.fn().mockRejectedValue(new Error('500'))
    const out = await saveAndAssign(saved('c1'), assign, 'j1')
    expect(out).toEqual({ candidateId: 'c1', assigned: false })
  })

  it('a save without an id cannot be assigned, and says so', async () => {
    const assign = vi.fn()
    const out = await saveAndAssign(saved(null), assign, 'j1')
    expect(assign).not.toHaveBeenCalled()
    expect(out).toEqual({ candidateId: null, assigned: false })
  })

  it('a failed save throws and assigns nothing', async () => {
    const assign = vi.fn()
    await expect(
      saveAndAssign(() => Promise.reject(new Error('422')), assign, 'j1'),
    ).rejects.toThrow('422')
    expect(assign).not.toHaveBeenCalled()
  })
})
