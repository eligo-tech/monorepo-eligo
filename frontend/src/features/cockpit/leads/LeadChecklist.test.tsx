import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import type { ChecklistStepDTO, ContactRowDTO } from '@/api/types'
import { t } from '@/i18n'

import { ContactRow } from '../screens/ContactListScreen'
import { interactionLabel } from '../ui/interactionKinds'
import { CHECKLIST_STEPS, LeadChecklist, checklistLabel, checklistTitle } from './LeadChecklist'

// ELI-81: „1. Kontaktanfrage 2. Anruf 3. E-Mail Vorstellung 4. Profile
// gesendet 5. FollowUp … mit Kästchen zu abticken.“
// Mirrors backend/tests/test_lead_checklist_eli81.py.

const steps = (done: string[] = []): ChecklistStepDTO[] =>
  CHECKLIST_STEPS.map((key) => ({
    key,
    done: done.includes(key),
    at: done.includes(key) ? '2026-11-15T12:00:00Z' : null,
    by: done.includes(key) ? 'Jonas Maier' : null,
  }))

const row = (over: Partial<ContactRowDTO> = {}): ContactRowDTO =>
  ({
    manager_id: 'm1', company_id: 'c1', company_name: 'Telis Finanz AG', full_name: 'Ina Dorsch',
    role_title: null, phone: null, email: null, linkedin_url: null, xing_url: null,
    added_at: '2026-11-10T09:00:00Z', source: 'public_web', source_detail: null, art14_outstanding: false,
    last_outcome: null, last_call_at: null, last_call_by: null, next_action_at: null, due: false,
    ...over,
  }) as ContactRowDTO

const chips = (html: string) => html.match(/data-step="/g)?.length ?? 0

describe('ELI-81 lead checklist', () => {
  it('has the five steps in the ticket order and labels them', () => {
    expect([...CHECKLIST_STEPS]).toEqual(['contact_request', 'call', 'intro_email', 'profiles_sent', 'follow_up'])
    expect(CHECKLIST_STEPS.map(checklistLabel)).toEqual([
      t('Kontaktanfrage'),
      t('Anruf'),
      t('E-Mail Vorstellung'),
      t('Profile gesendet'),
      t('FollowUp'),
    ])
  })

  it('the Leads row renders the five chips', () => {
    const html = renderToStaticMarkup(
      <ContactRow row={row({ checklist: steps(['call']) })} showCompany onCalled={() => {}} />,
    )
    expect(chips(html)).toBe(5)
    expect(html).toContain('data-step="call" data-done="true"')
    expect(html).toContain('data-step="contact_request" data-done="false"')
  })

  it('a ticked box says when and by whom; an open one says what a click does', () => {
    const done = steps(['profiles_sent'])
    expect(checklistTitle(done[3])).toContain('Jonas Maier')
    expect(checklistTitle(done[3])).toMatch(/15/)
    expect(checklistTitle(done[0])).toBe(t('Abhaken: wird als Notiz mit Ihrem Namen gespeichert'))
  })

  it('a ticked box is not a button — nothing can be unticked', () => {
    const html = renderToStaticMarkup(<LeadChecklist managerId="m1" steps={steps(CHECKLIST_STEPS.slice())} />)
    expect(html).not.toContain('<button')
    const open = renderToStaticMarkup(<LeadChecklist managerId="m1" steps={steps()} />)
    expect(open.match(/<button/g)?.length).toBe(5)
  })

  it('shows nothing without data rather than five false boxes', () => {
    expect(renderToStaticMarkup(<LeadChecklist managerId="m1" steps={[]} />)).toBe('')
  })

  it('names the new note kinds in the history', () => {
    expect(interactionLabel('contact_request')).toBe(t('Kontaktanfrage'))
    expect(interactionLabel('intro_email')).toBe(t('E-Mail Vorstellung'))
    expect(interactionLabel('follow_up')).toBe(t('FollowUp'))
  })

  // ELI-88: "user zu technisch" — the lead page printed
  // "Anruf · 18.11.2026, 12:00 · user_3LC4zJ88lXZQ3nkU7HHtROiru6X". The
  // recorded actor is a Clerk id when the session token carries no name;
  // it must read as the colleague's name, or not at all.
  it('names the colleague behind a Clerk id, and never prints the raw id', () => {
    const id = 'user_3LC4zJ88lXZQ3nkU7HHtROiru6X'
    const done = { ...steps(['call'])[1], by: id }
    expect(checklistTitle(done, new Map([[id, 'Thomas Bausch']]))).toContain('Thomas Bausch')
    expect(checklistTitle(done, new Map())).not.toContain('user_')
    expect(checklistTitle(done, new Map())).toContain(t('unbekannt'))
    const html = renderToStaticMarkup(
      <LeadChecklist full managerId="m1" steps={steps(['call']).map((st) => (st.done ? { ...st, by: id } : st))} />,
    )
    expect(html).not.toContain('user_')
  })
})
