// "Unternehmen" (ELI-33): every company of this workspace — clients from the
// import and companies whose contacts were taken from Markt — filtered by
// Alle / Kunden / Leads, and one page per company (`#companies/<id>`) with its
// managers, leads, mandates and the switchboard from its Impressum. A manager
// can be added right there; names link to the manager (`#managers/<id>`).

import { t } from '@/i18n'
import { locale } from '@/i18n/format'

import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Briefcase, Building2, Mail, MapPin, Newspaper, Phone, Plus, Search, UserCheck, UserRound, Users } from 'lucide-react'
import { api } from '@/api/client'
import { FrameworkContractLine } from './FrameworkContractLine'
import { AgencyLine, MergeCompany } from './CompanyMerge'
import type { CompanyOverviewRowDTO, CompanyPersonDTO, CompanyStatus, MarketSuggestionDTO } from '@/api/types'
import { useAsync } from '@/hooks/useAsync'
import { cn } from '@/lib/cn'
import { ReaddDeclined, withReaddConfirm } from '../erasure/readd'
import { NoInterestChip } from '../leads/NoInterest'
import { NewLead } from '../leads/NewLead'
import { isAdmin, useMe } from '../useMe'
import { toLeadRefusal } from '../leads/manualLead'
import { Button, FIELD } from '../ui/forms'
import { Chip, Panel, SectionHeader, SegmentedControl } from '../ui/primitives'
import {
  type CompanyKind,
  EMPTY_COMPANY_FORM,
  existingCompanyId,
  filterCompanies,
  kindCounts,
  type NewCompanyForm,
  newCompanyPayload,
} from '../ui/companyList'
import { JOB_STATUS_TONE, jobStatus, jobStatusLabel } from '../ui/jobStatus'
import { telHref } from '../ui/switchboard'
import { SwitchboardLine } from '../ui/SwitchboardLine'
import { CareersLink, OpenJobs } from '../ui/OpenJobsList'
import { CreatedByChip, CreatedByFilter, CreatedByLine } from '../ui/createdBy'
import { useCreators } from '../data/useCreators'

const day = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString(locale(), { day: '2-digit', month: '2-digit', year: 'numeric' }) : null

/** `#companies/<id>` is the page; `#companies/<id>/lead` opens it with the
 *  "+ Lead" form (ELI-78 — the Markt card's "Lead anlegen"). */
export function companyDetail(detail: string): { id: string; newLead: boolean } {
  const [id, what] = detail.split('/')
  return { id, newLead: what === 'lead' }
}

export function CompanyScreen({
  companyId,
  onSelect,
}: {
  companyId: string | null
  onSelect: (id: string | null) => void
}) {
  const detail = companyId ? companyDetail(companyId) : null
  return detail ? (
    <CompanyPage
      companyId={detail.id}
      startWithLead={detail.newLead}
      onBack={() => onSelect(null)}
      onOpen={onSelect}
    />
  ) : (
    <CompanyList onOpen={onSelect} />
  )
}

function CompanyList({ onOpen }: { onOpen: (id: string) => void }) {
  // ELI-69: "Angelegt von" — '' Alle, 'me' Ich, else an account id; the server filters.
  const [createdBy, setCreatedBy] = useState('')
  const creators = useCreators('companies')
  const rows = useAsync<CompanyOverviewRowDTO[]>(() => api.companiesOverview(createdBy), [createdBy])
  const [kind, setKind] = useState<CompanyKind>('all')
  const [q, setQ] = useState('')
  const [adding, setAdding] = useState(false)
  const all = rows.data ?? []
  const counts = kindCounts(all)
  const shown = useMemo(() => filterCompanies(all, kind, q), [all, kind, q])

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <SectionHeader
          title={t('Unternehmen')}
          hint={t('Alle Unternehmen dieses Workspaces — Kunden mit Managern und Unternehmen mit neuen Leads aus dem Markt.')}
          icon={<Building2 className="h-4 w-4" />}
        />
        {!adding && (
          <Button tone="primary" onClick={() => setAdding(true)}>
            {t('+ Unternehmen')}
          </Button>
        )}
      </div>
      {adding && <NewCompany onCancel={() => setAdding(false)} onOpen={onOpen} />}
      <Panel className="p-4">
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <SegmentedControl
            size="sm"
            value={kind}
            onChange={setKind}
            options={[
              { key: 'all', label: t('Alle ({n})', { n: String(counts.all) }) },
              { key: 'clients', label: t('Kunden ({n})', { n: String(counts.clients) }) },
              { key: 'leads', label: t('Leads ({n})', { n: String(counts.leads) }) },
              { key: 'review', label: t('Zu prüfen ({n})', { n: String(counts.review) }) },
            ]}
          />
          <div className="relative min-w-[200px] flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-cockpit-faint" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={t('Unternehmen oder Ort')}
              className={cn(FIELD, 'pl-8')}
            />
          </div>
          <CreatedByFilter value={createdBy} onChange={setCreatedBy} creators={creators} />
        </div>
        {rows.error && <p className="text-[13px] text-coral-400">{t('Unternehmen konnten nicht geladen werden.')}</p>}
        {rows.loading && !rows.data && <p className="text-[13px] text-cockpit-faint">{t('lädt…')}</p>}
        {rows.data && shown.length === 0 && (
          <p className="text-[13px] text-cockpit-dim">{t('Kein Unternehmen passt zu dieser Auswahl.')}</p>
        )}
        <ul>
          {shown.map((c) => (
            <CompanyListItem key={c.id} company={c} onOpen={onOpen} />
          ))}
        </ul>
      </Panel>
    </div>
  )
}

function PersonRow({ person, href, action }: { person: CompanyPersonDTO; href: string; action?: ReactNode }) {
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-cockpit-line/60 py-2 last:border-0">
      <a href={href} className="min-w-0 flex-1 text-[14px] text-cockpit-text hover:text-mint-400">
        {person.full_name}
        {person.role_title && <span className="ml-2 text-[13px] text-cockpit-faint">{person.role_title}</span>}
      </a>
      {person.no_interest_at && <NoInterestChip since={person.no_interest_at} reason={person.removed_reason} />}
      <span className="flex flex-wrap items-center gap-3 font-mono text-[12px] text-cockpit-dim">
        {person.phone && (
          <a href={telHref(person.phone)} className="flex items-center gap-1 hover:text-mint-400">
            <Phone className="h-3.5 w-3.5 text-cockpit-faint" />
            {person.phone}
          </a>
        )}
        {person.email && (
          <a href={`mailto:${person.email}`} className="flex items-center gap-1 hover:text-mint-400">
            <Mail className="h-3.5 w-3.5 text-cockpit-faint" />
            {person.email}
          </a>
        )}
        {person.last_contact_at && (
          <span className="text-cockpit-faint">{t('zuletzt {date}', { date: day(person.last_contact_at) ?? '' })}</span>
        )}
      </span>
      {action}
    </li>
  )
}

/** ELI-68: a lead of this company, made a manager right here — the same
 *  `POST /managers/{id}/promote` as "Zu Managern" on the Leads list. A lead
 *  with "Kein Interesse" is not offered it: the way back is on the person. */
export function LeadRow({ person, onPromoted }: { person: CompanyPersonDTO; onPromoted: () => void }) {
  const [moving, setMoving] = useState(false)
  const [failed, setFailed] = useState(false)
  const promote = async () => {
    setMoving(true)
    setFailed(false)
    try {
      await api.promoteManager(person.id)
      onPromoted() // re-read: the person now sits under Manager
    } catch {
      setFailed(true)
    } finally {
      setMoving(false)
    }
  }
  return (
    <PersonRow
      person={person}
      // ELI-60: a "Kein Interesse" lead is not on the Leads list — open the person.
      href={person.no_interest_at ? `#managers/${person.id}` : '#leads'}
      action={
        !person.no_interest_at && (
          <span className="flex items-center gap-2" title={t('Erstkontakt erledigt — als Manager übernehmen.')}>
            {failed && <span className="text-[13px] text-coral-400">{t('Speichern fehlgeschlagen.')}</span>}
            <Button onClick={promote} disabled={moving}>
              <UserCheck className="h-4 w-4" />
              {t('Zu Managern')}
            </Button>
          </span>
        )
      }
    />
  )
}

/** ELI-78: a manager of this company. One added by hand that nobody has
 *  spoken to yet can still be moved to Leads ("Zu Leads", the reverse of
 *  "Zu Managern") — the person found for a Markt company that named nobody. */
export function ManagerRow({ person, onMoved }: { person: CompanyPersonDTO; onMoved: () => void }) {
  const [moving, setMoving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const move = async () => {
    setMoving(true)
    setError(null)
    try {
      await api.managerToLead(person.id)
      onMoved() // re-read: the person now sits under Leads
    } catch (e) {
      setError(toLeadRefusal(e) ?? t('Speichern fehlgeschlagen.'))
    } finally {
      setMoving(false)
    }
  }
  return (
    <PersonRow
      person={person}
      href={`#managers/${person.id}`}
      action={
        person.can_be_lead && (
          <span className="flex items-center gap-2" title={t('Noch kein Kontakt — unter Leads führen.')}>
            {error && <span className="text-[13px] text-coral-400">{error}</span>}
            <Button onClick={move} disabled={moving}>
              <Users className="h-4 w-4" />
              {t('Zu Leads')}
            </Button>
          </span>
        )
      }
    />
  )
}

/** One row of the Unternehmen list. */
export function CompanyListItem({ company: c, onOpen }: { company: CompanyOverviewRowDTO; onOpen: (id: string) => void }) {
  return (
    <li className="border-b border-cockpit-line/60 last:border-0">
      <button
        type="button"
        onClick={() => onOpen(c.id)}
        className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 py-2.5 text-left hover:bg-white/[0.02]"
      >
        <span className="flex min-w-0 flex-1 items-center gap-2 text-[14px] font-medium text-cockpit-text">
          <Building2 className="h-4 w-4 shrink-0 text-cockpit-faint" />
          <span className="truncate">{c.name}</span>
          {c.location && <span className="truncate text-[13px] font-normal text-cockpit-faint">{c.location}</span>}
        </span>
        <span className="flex items-center gap-3 font-mono text-[12px] text-cockpit-dim">
          {c.managers > 0 && <span>{t('{n} Manager', { n: String(c.managers) })}</span>}
          {c.leads > 0 && <Chip tone="gold">{t('{n} Leads', { n: String(c.leads) })}</Chip>}
          {c.status === 'client' && c.managers === 0 && <Chip tone="mint">{t('Kunde')}</Chip>}
          {c.leads === 0 && c.status === 'lead' && <Chip tone="gold">{t('Lead')}</Chip>}
          {c.leads === 0 && !c.status && c.markt_lead && (
            <Chip tone="gold" title={t('Aus dem Markt übernommen — noch ohne Ansprechpartner.')}>
              {t('Lead')}
            </Chip>
          )}
          {c.mandates > 0 && <span>{t('{n} Mandate', { n: String(c.mandates) })}</span>}
          {(c.to_review ?? 0) > 0 && (
            <Chip tone="lav" title={t('Im Markt gibt es Unternehmen gleichen Namens — bitte bestätigen oder verwerfen.')}>
              {t('prüfen')}
            </Chip>
          )}
          {c.last_contact_at && (
            <span className="text-cockpit-faint">{t('zuletzt {date}', { date: day(c.last_contact_at) ?? '' })}</span>
          )}
          {/* ELI-69: who added this company — nothing when unknown. */}
          <CreatedByChip userId={c.created_by_user_id} name={c.created_by_name} />
        </span>
      </button>
    </li>
  )
}

function CompanyPage({
  companyId,
  startWithLead = false,
  onBack,
  onOpen,
}: {
  companyId: string
  startWithLead?: boolean
  onBack: () => void
  /** ELI-79: after a merge, the kept company opens. */
  onOpen: (id: string) => void
}) {
  // ELI-79: a merge deletes the duplicate row, so it is admin-only (ELI-27).
  const admin = isAdmin(useMe())
  const [bump, setBump] = useState(0)
  // ELI-78: "+ Lead" for THIS company — open at once when the Markt card sent us.
  const [leadOpen, setLeadOpen] = useState(startWithLead)
  const leadRef = useRef<HTMLDivElement>(null)
  const page = useAsync(() => api.companyPage(companyId), [companyId, bump])
  const data = page.data
  const loaded = data?.company.id
  // Closed, the address is the page again — a reload or Back does not reopen it.
  const closeLead = () => {
    setLeadOpen(false)
    if (window.location.hash.endsWith('/lead')) window.history.replaceState(null, '', `#companies/${companyId}`)
  }
  useEffect(() => {
    if (leadOpen && loaded) leadRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [leadOpen, loaded])

  return (
    <div className="space-y-5">
      <button
        type="button"
        onClick={onBack}
        className="flex items-center gap-1 font-mono text-[11px] uppercase tracking-[0.12em] text-cockpit-faint hover:text-cockpit-text"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        {t('Unternehmen')}
      </button>
      {page.error && <p className="text-[13px] text-coral-400">{t('Unternehmen konnte nicht geladen werden.')}</p>}
      {data && (
        <>
          <header>
            <h1 className="text-[36px] font-semibold leading-tight tracking-tight text-cockpit-text">{data.company.name}</h1>
            <p className="mt-1 flex flex-wrap items-center gap-x-3 text-[14px] text-cockpit-dim">
              {data.company.location && (
                <span className="flex items-center gap-1">
                  <MapPin className="h-3.5 w-3.5 text-cockpit-faint" />
                  {data.company.location}
                </span>
              )}
              {data.company.industry && <span>{data.company.industry}</span>}
              <CareersLink market={data.market} />
            </p>
            {/* ELI-69: who added this company — set by the system. */}
            <p className="mt-2">
              <CreatedByLine userId={data.company.created_by_user_id} name={data.company.created_by_name} />
            </p>
            <StatusSwitch
              companyId={data.company.id}
              status={data.company.status ?? null}
              decided={!!data.company.status_set}
              onDone={() => setBump((b) => b + 1)}
            />
            {/* ELI-64: counted by Tracking › Rahmenvertrag abgeschlossen. */}
            <FrameworkContractLine
              companyId={data.company.id}
              signedOn={data.company.framework_contract_on ?? null}
              byName={data.company.framework_contract_by_name ?? null}
              onDone={() => setBump((b) => b + 1)}
            />
            {/* ELI-79: Markt's name rule, correctable for this workspace. */}
            <AgencyLine
              companyId={data.company.id}
              agency={data.company.agency}
              onDone={() => setBump((b) => b + 1)}
            />
            {data.switchboard && (
              <div className="mt-2">
                <SwitchboardLine board={data.switchboard} />
              </div>
            )}
            {/* ELI-79: a company held twice becomes one. Admins only (ELI-27). */}
            {admin && (
              <MergeCompany companyId={data.company.id} companyName={data.company.name} onMerged={onOpen} />
            )}
          </header>

          <Panel className="p-4">
            <SectionHeader
              title={t('Offene Stellen im Markt')}
              hint={data.market.linked ? String(data.market.total) : undefined}
              icon={<Newspaper className="h-4 w-4" />}
            />
            <div className="mt-2 space-y-3">
              {!data.market.linked && (data.suggestions?.length ?? 0) > 0 ? (
                <MarketSuggestions
                  companyId={data.company.id}
                  suggestions={data.suggestions ?? []}
                  onDone={() => setBump((b) => b + 1)}
                />
              ) : (
                <OpenJobs market={data.market} />
              )}
              {data.market.linked && <UndoLink companyId={data.company.id} onDone={() => setBump((b) => b + 1)} />}
            </div>
          </Panel>

          <Panel className="p-4">
            <div className="mb-2 flex items-center justify-between gap-3">
              <SectionHeader title={t('Manager')} hint={String(data.managers.length)} icon={<UserRound className="h-4 w-4" />} />
            </div>
            {data.managers.length === 0 && (
              <p className="text-[13px] text-cockpit-dim">{t('Noch kein Manager bei diesem Unternehmen.')}</p>
            )}
            <ul>
              {data.managers.map((m) => (
                <ManagerRow key={m.id} person={m} onMoved={() => setBump((b) => b + 1)} />
              ))}
            </ul>
            <AddManager
              companyId={data.company.id}
              companyName={data.company.name}
              onAdded={() => setBump((b) => b + 1)}
              beside={
                !leadOpen && (
                  <Button onClick={() => setLeadOpen(true)} title={t('Erscheint unter Leads — für eine Person, mit der noch kein Kontakt war.')}>
                    <Plus className="h-4 w-4" />
                    {t('Lead')}
                  </Button>
                )
              }
            />
            {leadOpen && (
              <div className="mt-3" ref={leadRef}>
                <NewLead
                  company={{ id: data.company.id, name: data.company.name }}
                  onCancel={closeLead}
                  onSaved={() => {
                    closeLead()
                    setBump((b) => b + 1)
                  }}
                />
              </div>
            )}
          </Panel>

          {data.leads.length > 0 && (
            <Panel className="p-4">
              <SectionHeader
                title={t('Leads')}
                hint={t('Neue Kontakte aus dem Markt — nach dem Erstkontakt „Zu Managern“.')}
                icon={<Users className="h-4 w-4" />}
              />
              <ul className="mt-2">
                {data.leads.map((m) => (
                  <LeadRow key={m.id} person={m} onPromoted={() => setBump((b) => b + 1)} />
                ))}
              </ul>
            </Panel>
          )}

          <Panel className="p-4">
            <SectionHeader title={t('Mandate')} hint={String(data.mandates.length)} icon={<Briefcase className="h-4 w-4" />} />
            {data.mandates.length === 0 ? (
              <p className="mt-2 text-[13px] text-cockpit-dim">{t('Keine Mandate bei diesem Unternehmen.')}</p>
            ) : (
              <ul className="mt-2">
                {data.mandates.map((j) => (
                  <li key={j.id} className="flex items-center gap-3 border-b border-cockpit-line/60 py-2 last:border-0">
                    <a href={`#cockpit/${j.id}`} className="flex-1 text-[14px] text-cockpit-text hover:text-mint-400">
                      {j.title}
                    </a>
                    {j.location && <span className="text-[13px] text-cockpit-faint">{j.location}</span>}
                    <Chip tone={JOB_STATUS_TONE[jobStatus(j.status)]}>{jobStatusLabel(jobStatus(j.status))}</Chip>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </>
      )}
    </div>
  )
}

const STATUS_OPTIONS = () => [
  { key: 'lead' as const, label: t('Lead') },
  { key: 'client' as const, label: t('Kunde') },
]

/** ELI-43 "+ Unternehmen": Name, Ort, Website, Lead or Kunde. A duplicate
 *  (409) offers the company that is already here; saved, its page opens. */
function NewCompany({ onCancel, onOpen }: { onCancel: () => void; onOpen: (id: string) => void }) {
  const [form, setForm] = useState<NewCompanyForm>(EMPTY_COMPANY_FORM)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [existing, setExisting] = useState<string | null>(null)
  const payload = newCompanyPayload(form)
  const set = (patch: Partial<NewCompanyForm>) => {
    setForm((f) => ({ ...f, ...patch }))
    setExisting(null)
  }

  async function save() {
    if (!payload) return
    setBusy(true)
    setError(null)
    setExisting(null)
    try {
      const made = await api.createCompany(payload)
      onOpen(made.id)
    } catch (e) {
      const id = e instanceof Error ? existingCompanyId(e.message) : null
      if (id) setExisting(id)
      else setError(t('Nicht gespeichert — bitte erneut versuchen.'))
    }
    setBusy(false)
  }

  return (
    <Panel className="p-4">
      <form
        className="grid gap-2 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <input
          className={FIELD}
          placeholder={t('Name *')}
          value={form.name}
          onChange={(e) => set({ name: e.target.value })}
          required
          autoFocus
        />
        <input className={FIELD} placeholder={t('Ort')} value={form.location} onChange={(e) => set({ location: e.target.value })} />
        <input className={FIELD} placeholder={t('Website')} value={form.website} onChange={(e) => set({ website: e.target.value })} />
        <SegmentedControl size="sm" value={form.status} onChange={(status) => set({ status })} options={STATUS_OPTIONS()} />
        <p className="text-[12px] text-cockpit-faint sm:col-span-2">
          {t('Mit Ort wird das Unternehmen gleich mit seinen Stellen im Markt verknüpft, wenn Name und Ort genau passen.')}
        </p>
        <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
          <Button type="submit" tone="primary" disabled={busy || !payload}>
            {t('Speichern')}
          </Button>
          <Button onClick={onCancel}>{t('Abbrechen')}</Button>
          {existing && (
            <span className="flex items-center gap-2 text-[13px] text-gold-400">
              {t('Dieses Unternehmen gibt es hier schon.')}
              <Button onClick={() => onOpen(existing)}>{t('Vorhandenes Unternehmen öffnen')}</Button>
            </span>
          )}
          {error && <span className="text-[13px] text-coral-400">{error}</span>}
        </div>
      </form>
    </Panel>
  )
}

/** ELI-43: Lead / Kunde, set by a person — recorded with a receipt. */
function StatusSwitch({
  companyId,
  status,
  decided,
  onDone,
}: {
  companyId: string
  status: CompanyStatus | null
  /** Set by a person. A derived status can still be clicked to confirm it. */
  decided: boolean
  onDone: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function change(next: CompanyStatus | 'unset') {
    if (next === 'unset' || (decided && next === status) || busy) return
    setBusy(true)
    setError(null)
    try {
      await api.setCompanyStatus(companyId, next)
      onDone()
    } catch {
      setError(t('Nicht gespeichert — bitte erneut versuchen.'))
    }
    setBusy(false)
  }

  return (
    <div className="mt-2 flex flex-wrap items-center gap-2">
      <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-cockpit-faint">{t('Status')}</span>
      <SegmentedControl<CompanyStatus | 'unset'>
        size="sm"
        value={status ?? 'unset'}
        onChange={(next) => void change(next)}
        options={STATUS_OPTIONS()}
      />
      {error && <span className="text-[13px] text-coral-400">{error}</span>}
    </div>
  )
}

function AddManager({
  companyId,
  companyName,
  onAdded,
  beside,
}: {
  companyId: string
  companyName: string
  onAdded: () => void
  /** ELI-78: "+ Lead", next to the button. */
  beside?: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [role, setRole] = useState('')
  const [email, setEmail] = useState('')
  const [phone, setPhone] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open)
    return (
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button onClick={() => setOpen(true)}>
          <Plus className="h-4 w-4" />
          {t('Manager hinzufügen')}
        </Button>
        {beside}
      </div>
    )

  async function save() {
    if (!name.trim()) return
    setBusy(true)
    setError(null)
    try {
      await withReaddConfirm((override) =>
        api.createManager({
          override_suppression: override || undefined,
          company_id: companyId,
          full_name: name.trim(),
          role_title: role.trim() || null,
          email: email.trim() || null,
          phone: phone.trim() || null,
          source: 'self_reported',
          source_detail: t('Bei {company} von Hand erfasst', { company: companyName }),
        }),
      )
      setName('')
      setRole('')
      setEmail('')
      setPhone('')
      setOpen(false)
      onAdded()
    } catch (e) {
      setError(e instanceof ReaddDeclined ? e.message : t('Nicht gespeichert — bitte erneut versuchen.'))
    }
    setBusy(false)
  }

  return (
    <form
      className="mt-3 grid gap-2 sm:grid-cols-2"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <input className={FIELD} placeholder={t('Name *')} value={name} onChange={(e) => setName(e.target.value)} required />
      <input className={FIELD} placeholder={t('Rolle')} value={role} onChange={(e) => setRole(e.target.value)} />
      <input className={FIELD} type="email" placeholder={t('E-Mail')} value={email} onChange={(e) => setEmail(e.target.value)} />
      <input className={FIELD} placeholder={t('Telefon')} value={phone} onChange={(e) => setPhone(e.target.value)} />
      <div className="flex items-center gap-2 sm:col-span-2">
        <Button type="submit" tone="primary" disabled={busy || !name.trim()}>
          {t('Speichern')}
        </Button>
        <Button onClick={() => setOpen(false)}>{t('Abbrechen')}</Button>
        {error && <span className="text-[13px] text-coral-400">{error}</span>}
      </div>
    </form>
  )
}


/** ELI-33 step 2b: the same name in Markt, in another or unknown town. A
 *  person picks the right site(s) — or none — so the company's open jobs show
 *  and a lead taken from Markt lands here instead of on a duplicate. */
function MarketSuggestions({
  companyId,
  suggestions,
  onDone,
}: {
  companyId: string
  suggestions: MarketSuggestionDTO[]
  onDone: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function run(action: () => Promise<unknown>) {
    setBusy(true)
    setError(null)
    try {
      await action()
      onDone()
    } catch {
      setError(t('Nicht gespeichert — bitte erneut versuchen.'))
    }
    setBusy(false)
  }

  return (
    <div className="space-y-2">
      <p className="text-[13px] text-cockpit-dim">
        {t('Im Markt gibt es Unternehmen gleichen Namens an anderen Orten. Ist eines davon dieses Unternehmen?')}
      </p>
      <ul>
        {suggestions.map((s) => (
          <li
            key={s.hub_company_id}
            className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-cockpit-line/60 py-2 last:border-0"
          >
            <span className="min-w-0 flex-1">
              <span className="text-[14px] text-cockpit-text">{s.name}</span>
              <span className="ml-2 text-[13px] text-cockpit-faint">
                {[s.postal_code, s.city].filter(Boolean).join(' ') || t('Ort unbekannt')}
              </span>
              {s.sample_titles.length > 0 && (
                <span className="block truncate text-[12px] text-cockpit-faint">{s.sample_titles.join(' · ')}</span>
              )}
            </span>
            <span className="font-mono text-[12px] text-cockpit-dim">
              {t('{n} offene Stellen', { n: String(s.open_ads) })}
            </span>
            <Button
              tone="primary"
              disabled={busy}
              // The sites shown and not picked are a same-name firm elsewhere.
              onClick={() =>
                run(() =>
                  api.confirmMarketLink(
                    companyId,
                    [s.hub_company_id],
                    suggestions.map((o) => o.hub_company_id).filter((id) => id !== s.hub_company_id),
                  ),
                )
              }
            >
              {t('Das ist unser Unternehmen')}
            </Button>
          </li>
        ))}
      </ul>
      <div className="flex items-center gap-3">
        {suggestions.length > 1 && (
          <Button
            disabled={busy}
            title={t('Ein Unternehmen mit mehreren Standorten: alle gehören dazu.')}
            onClick={() => run(() => api.confirmMarketLink(companyId, suggestions.map((s) => s.hub_company_id)))}
          >
            {t('Alle davon')}
          </Button>
        )}
        <Button
          disabled={busy}
          onClick={() => run(() => api.dismissMarketSites(companyId, suggestions.map((s) => s.hub_company_id)))}
        >
          {t('Keiner davon')}
        </Button>
        {error && <span className="text-[13px] text-coral-400">{error}</span>}
      </div>
    </div>
  )
}

/** ELI-33: undo a wrong link — two steps, no browser dialog. */
function UndoLink({ companyId, onDone }: { companyId: string; onDone: () => void }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  if (!asking)
    return (
      <button
        type="button"
        onClick={() => setAsking(true)}
        className="font-mono text-[11px] text-cockpit-faint hover:text-coral-400"
      >
        {t('Falsches Unternehmen? Verknüpfung lösen')}
      </button>
    )
  return (
    <span className="flex items-center gap-2 text-[12px] text-cockpit-dim">
      {t('Verknüpfung mit dem Markt lösen? Sie wird nicht automatisch wiederhergestellt.')}
      <Button
        tone="danger"
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          try {
            await api.undoMarketLink(companyId)
            onDone()
          } finally {
            setBusy(false)
            setAsking(false)
          }
        }}
      >
        {t('Lösen')}
      </Button>
      <Button onClick={() => setAsking(false)}>{t('Abbrechen')}</Button>
    </span>
  )
}
