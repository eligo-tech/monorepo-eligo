import { describe, expect, it } from 'vitest'

import { showsLeadChecklist } from './ManagerProfile'

// ELI-93: "Checkliste NUR bei Leads". The Kontaktanfrage · Anruf · E-Mail
// Vorstellung · Profile gesendet · FollowUp boxes are the business-
// development routine for a lead (ELI-81); on a client's manager they are
// noise — and ELI-88 asked the same of „Kontaktanfrage“.
describe('the checklist on a manager page (ELI-93)', () => {
  it('shows for a lead', () => {
    expect(showsLeadChecklist('bus_dev')).toBe(true)
  })

  it('does not show for a manager, or a record of unknown stage', () => {
    expect(showsLeadChecklist('client')).toBe(false)
    expect(showsLeadChecklist('active')).toBe(false)
    expect(showsLeadChecklist(null)).toBe(false)
    expect(showsLeadChecklist(undefined)).toBe(false)
  })
})
