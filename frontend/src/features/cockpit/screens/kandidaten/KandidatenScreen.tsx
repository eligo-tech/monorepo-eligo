// "Kandidaten" — the record list, as a cockpit screen.
//
// The whole pool, live from /candidates. Free-text search, AND-semantics skill
// filtering and CSV export are unchanged from the original view; only the surface
// is cockpit now.
//
// TWO numbers, because one was lying. The column used to read "Verif." and
// showed the share of key fields that had a VALUE — completeness wearing the
// word "verified" — and because only a manual edit ever recomputed it, 446 of
// 447 records showed 0%. Now: `Vollständig` is how much of the profile is
// filled in, and `Beleg` is how much of it something actually checked against
// a source we can name. An imported record is legitimately 0% belegt.

import { t } from '@/i18n'

import { useEffect, useMemo, useState } from 'react'
import { ArrowDownUp, Check, Download, Search, SlidersHorizontal, Upload, UserRoundPlus, X } from 'lucide-react'
import { Avatar } from '@/components/ui/Avatar'
import { LinkedInMark } from '@/components/ui/LinkedInMark'
import type { Candidate } from '@/data/types'
import { api } from '@/api/client'
import { toCandidate } from '@/api/adapters'
import { useAsync } from '@/hooks/useAsync'
import { useRefreshOnFocus } from '@/hooks/useRefreshOnFocus'
import { cn } from '@/lib/cn'
import { searchScore, type SearchField } from '@/lib/search'
import { Chip, Panel, SectionHeader } from '../../ui/primitives'
import { Button, FIELD } from '../../ui/forms'
import { CandidateDrawer } from './CandidateDrawer'
import { CvUploadModal } from './CvUploadModal'
import { NewCandidate } from './NewCandidate'

type SortKey = 'created' | 'name' | 'verification'
const SORT_LABELS: Record<SortKey, string> = {
  created: t('Neueste zuerst'),
  name: t('Name (A–Z)'),
  verification: t('Beleg zuerst'),
}
const SORT_ORDER: SortKey[] = ['created', 'name', 'verification']

/** Verification thresholds — same ladder as the rest of the cockpit. */
/** Tone of the completeness bar — the same ladder as the rest of the cockpit. */
function verificationTone(v: number): 'mint' | 'gold' | 'coral' {
  if (v >= 90) return 'mint'
  if (v >= 75) return 'gold'
  return 'coral'
}
const TONE_TEXT = { mint: 'text-mint-400', gold: 'text-gold-400', coral: 'text-coral-400' } as const
const TONE_BAR = { mint: 'bg-mint-400', gold: 'bg-gold-400', coral: 'bg-coral-400' } as const

/** Download the given candidates as a CSV file (client-side, no backend call). */
function exportCsv(rows: Candidate[]): void {
  if (rows.length === 0) return
  const headers = [t('Name'), t('E-Mail'), t('Telefon'), t('Titel'), t('Unternehmen'), t('Standort'), t('Skills'), 'LinkedIn']
  const cell = (v: string) => `"${(v ?? '').replace(/"/g, '""')}"`
  const lines = [
    headers.join(','),
    ...rows.map((c) =>
      [
        c.name,
        c.email,
        c.phone,
        c.currentTitle,
        c.currentCompany,
        c.location,
        (c.profile?.allSkills ?? c.skills.map((s) => s.label)).join('; '),
        c.linkedinUrl ?? '',
      ]
        .map((v) => cell(String(v ?? '')))
        .join(','),
    ),
  ]
  const blob = new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `kandidaten-${new Date().toISOString().slice(0, 10)}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

/** Free-text haystack for one candidate row. */
/** What a candidate can be found by, and how much each field is worth.
 *
 *  Skills are one field rather than one per skill: a profile listing thirty
 *  technologies would otherwise outscore the person whose TITLE is the role,
 *  which is backwards — "Java" in a job title says more than "Java" among
 *  twenty-nine other words. */
function searchable(c: Candidate): SearchField[] {
  const skills = c.profile?.allSkills ?? c.skills.map((s) => s.label)
  return [
    { text: c.name, weight: 3 },
    { text: c.currentTitle, weight: 3 },
    { text: skills.join(' '), weight: 2.5 },
    { text: c.currentCompany, weight: 2 },
    { text: c.location, weight: 2 },
    { text: `${c.email} ${c.phone}`, weight: 1 },
  ]
}

/** Filter by technology. AND semantics — each added skill narrows the list. */
function SkillFilter({
  skills,
  selected,
  onToggle,
  onClear,
}: {
  skills: { label: string; count: number }[]
  selected: Set<string>
  onToggle: (s: string) => void
  onClear: () => void
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  // Same scorer as the list: a technology list is exactly where a typo is
  // likely ("kubernets", "postgre") and where an empty result is baffling.
  const shown = useMemo(() => {
    const term = q.trim()
    if (!term) return skills
    return skills
      .map((s) => ({ s, score: searchScore([{ text: s.label, weight: 1 }], term) }))
      .filter((r) => r.score > 0)
      .sort((a, b) => b.score - a.score || b.s.count - a.s.count)
      .map((r) => r.s)
  }, [skills, q])

  return (
    <div className="relative">
      <Button onClick={() => setOpen((o) => !o)}>
        <SlidersHorizontal className="h-4 w-4" />
        Filter
        {selected.size > 0 && (
          <span className="rounded-md bg-mint-800/70 px-1.5 font-mono text-[12px] text-mint-300">
            {selected.size}
          </span>
        )}
      </Button>

      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-40 mt-2 w-72 rounded-xl border border-cockpit-line bg-cockpit-surface p-2 shadow-panel">
            <div className="mb-2 flex items-center gap-2 rounded-lg border border-cockpit-line bg-cockpit-inset px-2.5 py-1.5 focus-within:border-mint-600">
              <Search className="h-4 w-4 shrink-0 text-cockpit-faint" />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder={t('Technologie suchen…')}
                className="w-full bg-transparent text-[13px] text-cockpit-text outline-none placeholder:text-cockpit-faint"
              />
            </div>

            <div className="max-h-64 overflow-y-auto">
              {shown.length === 0 && (
                <p className="px-2 py-3 text-center text-[13px] text-cockpit-faint">{t('Keine Treffer')}</p>
              )}
              {shown.map((s) => {
                const active = selected.has(s.label)
                return (
                  <button
                    key={s.label}
                    type="button"
                    onClick={() => onToggle(s.label)}
                    className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-white/[0.04]"
                  >
                    <span
                      className={cn(
                        'flex h-4 w-4 shrink-0 items-center justify-center rounded border',
                        active
                          ? 'border-mint-500 bg-mint-500 text-[#0f1a12]'
                          : 'border-cockpit-edge',
                      )}
                    >
                      {active && <Check className="h-3 w-3" strokeWidth={3} />}
                    </span>
                    <span className="flex-1 truncate text-[13px] text-cockpit-text">{s.label}</span>
                    <span className="font-mono text-[12px] text-cockpit-faint">{s.count}</span>
                  </button>
                )
              })}
            </div>

            {selected.size > 0 && (
              <button
                type="button"
                onClick={onClear}
                className="mt-2 w-full rounded-lg border border-cockpit-line py-1.5 font-mono text-[12px] text-cockpit-dim transition-colors hover:border-cockpit-edge hover:text-cockpit-text"
              >
                Zurücksetzen ({selected.size})
              </button>
            )}
          </div>
        </>
      )}
    </div>
  )
}

const GRID = 'grid-cols-[1.7fr_0.5fr_1.5fr_1fr_1.4fr_1.1fr_0.7fr]'
const COLUMNS = [
  t('Name'),
  'LI',
  t('E-Mail'),
  t('Telefon'),
  t('Erfahrung'),
  t('Skills'),
  t('Vollständig'),
]

export function KandidatenScreen({
  candidateId,
  onCandidateChange,
  onPipelineChanged,
}: {
  /** From the hash — `#kandidaten/<id>` opens that person's record straight
   *  away. The cockpit's process cards link here, and a colleague can be
   *  sent the link instead of "search for the anonymised senior". */
  candidateId?: string | null
  onCandidateChange?: (id: string | null) => void
  /** Assigning a candidate to a mandate changes the cockpit's board, and the
   *  next thing the recruiter does is open it. */
  onPipelineChanged?: () => void
} = {}) {
  // Deep-link: ?upload=1 opens the CV import dialog straight away.
  const [newOpen, setNewOpen] = useState(false)
  const [uploadOpen, setUploadOpen] = useState(
    () => new URLSearchParams(window.location.search).get('upload') === '1',
  )
  const [refreshKey, setRefreshKey] = useState(0)
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<SortKey>('created')
  const [skillFilter, setSkillFilter] = useState<Set<string>>(new Set())
  // ELI-104: only the people no CV is stored for — the ones to chase.
  const [withoutCv, setWithoutCv] = useState(false)
  const [selected, setSelected] = useState<Candidate | null>(null)
  const { data, loading, error } = useAsync(() => api.candidatesPage(), [refreshKey], {
    // A refresh nobody asked for must not blank the pool — see AsyncOptions.
    keepPrevious: true,
  })

  // Nothing pushes a colleague's edit to this screen; coming back to the tab
  // is when the recruiter looks again, so that is when it is re-read.
  useRefreshOnFocus(() => setRefreshKey((k) => k + 1))

  // Live data or nothing. There used to be a mock fallback here — five
  // invented people rendered whenever the call failed, which in a product
  // where the common failure is an expired session meant a recruiter saw
  // strangers in their own pool, indistinguishable from their candidates
  // except for a hint in the section header. An error says it is an error.
  const all = useMemo(() => (data ? data.items.map(toCandidate) : []), [data])
  // What the server says exists, against what this page holds. Searching and
  // filtering happen here, so the gap is the part of the pool no search on
  // this screen can reach.
  const poolTotal = data?.total ?? all.length
  const truncated = poolTotal > all.length

  // The hash drives the open record. Waiting for the list keeps one source of
  // truth for what a Candidate is — the drawer wants the adapted shape, not
  // a second fetch that could disagree with the row behind it.
  useEffect(() => {
    if (!candidateId) {
      setSelected(null)
      return
    }
    const match = all.find((c) => c.id === candidateId)
    if (match) setSelected(match)
  }, [candidateId, all])

  /** Opening writes the hash as well, so the address bar always names the
   *  record on screen — and the back button closes it. */
  function openCandidate(candidate: Candidate) {
    setSelected(candidate)
    onCandidateChange?.(candidate.id)
  }

  function closeDrawer() {
    setSelected(null)
    onCandidateChange?.(null)
  }

  // Distinct technologies across the pool, most common first (for the filter).
  const skillOptions = useMemo(() => {
    const counts = new Map<string, number>()
    for (const c of all) {
      for (const s of c.profile?.allSkills ?? c.skills.map((x) => x.label)) {
        counts.set(s, (counts.get(s) ?? 0) + 1)
      }
    }
    return [...counts.entries()]
      .map(([label, count]) => ({ label, count }))
      .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
  }, [all])

  const term = query.trim()
  // Relevance is the default ONLY while something is being searched for, and
  // only until the reader picks an order themselves. "Neueste zuerst" over a
  // search for "wildfly" answers a question nobody asked.
  const byRelevance = term !== '' && sort === 'created'

  const rows = useMemo(() => {
    // Scored, not merely matched: "Softwre Entwikler" still finds the person,
    // and "java münchen" works although no single field holds both words.
    let out = term
      ? all
          .map((c) => ({ c, score: searchScore(searchable(c), term) }))
          .filter((r) => r.score > 0)
          .sort((a, b) => b.score - a.score)
          .map((r) => r.c)
      : all
    if (skillFilter.size > 0) {
      out = out.filter((c) => {
        const have = new Set(
          (c.profile?.allSkills ?? c.skills.map((x) => x.label)).map((s) => s.toLowerCase()),
        )
        return [...skillFilter].every((s) => have.has(s.toLowerCase()))
      })
    }
    if (withoutCv) out = out.filter((c) => c.hasCv === false)
    const sorted = [...out]
    if (sort === 'name') sorted.sort((a, b) => a.name.localeCompare(b.name, 'de'))
    else if (sort === 'verification')
      sorted.sort(
        (a, b) => b.verification - a.verification || b.completeness - a.completeness,
      )
    else if (!byRelevance)
      sorted.sort((a, b) => (b.createdAt ?? '').localeCompare(a.createdAt ?? ''))
    return sorted
  }, [all, term, byRelevance, sort, skillFilter, withoutCv])
  const noCvCount = all.filter((c) => c.hasCv === false).length

  // The number that matters for the product's own claim: how much of the
  // pool rests on something checkable at all.
  const withEvidence = all.filter((c) => c.verification > 0).length

  const cycleSort = () =>
    setSort((s) => SORT_ORDER[(SORT_ORDER.indexOf(s) + 1) % SORT_ORDER.length])
  const toggleSkill = (s: string) =>
    setSkillFilter((prev) => {
      const next = new Set(prev)
      if (next.has(s)) next.delete(s)
      else next.add(s)
      return next
    })

  return (
    <div className="space-y-8">
      <header id="section-kandidaten" className="scroll-mt-24">
        <h1 className="text-[44px] font-semibold leading-tight tracking-tight text-cockpit-text">
          {t('Kandidaten')}
        </h1>
        <p className="mt-2 max-w-xl text-[16px] leading-relaxed text-cockpit-dim">
          {t('Der eigene Bestand — jedes Profil aus einem echten Dokument extrahiert und gegen seine Quelle geprüft.')}
        </p>
      </header>

      <section className="space-y-5">
        <SectionHeader
          id="section-liste"
          index="01"
          title={t('Bestand')}
          hint={error ? t('nicht erreichbar') : t('live aus dem Datensatz')}
        />

        {error && (
          <Panel className="p-5">
            <p className="text-[14px] text-coral-400">
              {t('Kandidaten konnten nicht geladen werden — ist die Sitzung noch gültig? (Die Liste bleibt leer, statt Beispieldaten zu zeigen.)')}
            </p>
          </Panel>
        )}

        <PoolStats
          all={all}
          rows={rows}
          truncated={truncated}
          poolTotal={poolTotal}
          byRelevance={byRelevance}
          skillOptions={skillOptions}
          withEvidence={withEvidence}
        />

        {/* Toolbar */}
        <div className="flex flex-wrap items-center gap-3">
          <label className="relative flex min-w-[16rem] flex-1 items-center">
            <Search className="pointer-events-none absolute left-3.5 h-[17px] w-[17px] text-cockpit-faint" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('Name, Titel, Skill oder Ort — Tippfehler erlaubt')}
              className={cn(FIELD, 'py-2.5 pl-11 pr-9 text-[15px]')}
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label={t('Suche zurücksetzen')}
                className="absolute right-3 text-cockpit-faint transition-colors hover:text-cockpit-text"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </label>

          <Button onClick={cycleSort}>
            <ArrowDownUp className="h-4 w-4" />
            <span className="text-cockpit-faint">{t('Sortiert nach')}</span>
            <span className="font-mono text-cockpit-text">{SORT_LABELS[sort]}</span>
          </Button>

          <SkillFilter
            skills={skillOptions}
            selected={skillFilter}
            onToggle={toggleSkill}
            onClear={() => setSkillFilter(new Set())}
          />

          <Button
            onClick={() => setWithoutCv((v) => !v)}
            title={t('Nur Kandidaten, zu denen kein CV gespeichert ist')}
            className={withoutCv ? 'border-gold-600 text-gold-300' : undefined}
          >
            {withoutCv && <Check className="h-4 w-4" />}
            {t('ohne CV')}
            <span className="font-mono text-[12px] text-cockpit-faint">{noCvCount}</span>
          </Button>

          <Button onClick={() => exportCsv(rows)} disabled={rows.length === 0}>
            <Download className="h-4 w-4" /> Export
          </Button>

          {/* Two ways in, named by what you have in your hand: a document,
              or only a conversation. */}
          <Button onClick={() => setNewOpen(true)}>
            <UserRoundPlus className="h-4 w-4" /> {t('Kandidat anlegen')}
          </Button>

          <Button tone="primary" onClick={() => setUploadOpen(true)}>
            <Upload className="h-4 w-4" /> {t('Kandidat aus CV')}
          </Button>
        </div>

        {/* Table */}
        <div>
          <div
            className={cn(
              'grid gap-4 border-b border-cockpit-line px-3 pb-2.5',
              'font-mono text-[11px] uppercase tracking-[0.1em] text-cockpit-faint',
              GRID,
            )}
          >
            {COLUMNS.map((c, i) => (
              <div
                key={c}
                // The verified column is the last one and is right-aligned.
                // Keyed off the POSITION, because the label it used to be
                // keyed off is translated now and would not match.
                className={i === COLUMNS.length - 1 ? 'text-right' : undefined}
              >
                {c}
              </div>
            ))}
          </div>

          {loading && rows.length === 0 && (
            <p className="py-16 text-center font-mono text-[13px] text-cockpit-faint">{t('Lädt…')}</p>
          )}

          {!loading && !error && rows.length === 0 && (
            <p className="py-16 text-center text-[14px] text-cockpit-dim">
              {t('Keine Kandidaten gefunden')}
              {query ? t(' für „{query}”', { query }) : ''}
              {skillFilter.size > 0
                ? t(' mit {skills}', { skills: [...skillFilter].join(', ') })
                : ''}
              {withoutCv ? t(' ohne CV') : ''}.
              {(query || skillFilter.size > 0 || withoutCv) && (
                <button
                  type="button"
                  onClick={() => {
                    setQuery('')
                    setSkillFilter(new Set())
                    setWithoutCv(false)
                  }}
                  className="ml-2 font-mono text-[12px] text-mint-300 transition-colors hover:text-cockpit-text"
                >
                  {t('Filter zurücksetzen')}
                </button>
              )}
            </p>
          )}

          {rows.map((c) => {
            const tone = verificationTone(c.verification)
            return (
              <div
                key={c.id}
                onClick={() => openCandidate(c)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) =>
                  (e.key === 'Enter' || e.key === ' ') && openCandidate(c)
                }
                className={cn(
                  'grid cursor-pointer items-center gap-4 border-b border-cockpit-line px-3 py-3.5',
                  'transition-colors hover:bg-white/[0.03]',
                  GRID,
                )}
              >
                <div className="flex min-w-0 items-center gap-3">
                  <Avatar initials={c.initials} tone={c.avatar} size="sm" />
                  <span className="truncate font-semibold leading-tight text-cockpit-text">
                    {c.name}
                  </span>
                  {/* ELI-104: whether a CV file is stored. Nothing when the
                      list did not say — absent is not "no CV". */}
                  {c.hasCv === true && (
                    <span
                      title={t('Ein CV ist gespeichert')}
                      className="shrink-0 rounded border border-mint-700 bg-mint-800/40 px-1.5 font-mono text-[11px] leading-5 text-mint-400"
                    >
                      CV
                    </span>
                  )}
                  {c.hasCv === false && (
                    <span
                      title={t('Kein CV gespeichert')}
                      className="shrink-0 whitespace-nowrap font-mono text-[11px] leading-5 text-cockpit-faint"
                    >
                      {t('kein CV')}
                    </span>
                  )}
                </div>

                <div className="flex items-center">
                  {c.linkedinUrl ? (
                    <LinkedInMark href={c.linkedinUrl} />
                  ) : (
                    <span className="font-mono text-cockpit-faint">—</span>
                  )}
                </div>

                <a
                  className="truncate font-mono text-[13px] text-mint-400 hover:underline"
                  href={`mailto:${c.email}`}
                  onClick={(e) => e.stopPropagation()}
                >
                  {c.email}
                </a>

                <div className="truncate font-mono text-[13px] text-cockpit-dim">{c.phone}</div>

                <div className="min-w-0 text-[14px] leading-snug">
                  <div className="truncate font-semibold text-cockpit-text">{c.currentTitle}</div>
                  <div className="truncate text-cockpit-faint">
                    {c.currentCompany}
                    {c.tenure !== '—' && <span className="font-mono"> · {c.tenure}</span>}
                    {c.extraRoles > 0 && <span className="font-mono"> +{c.extraRoles}</span>}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {c.skills.slice(0, 2).map((s) => (
                    <Chip key={s.label}>{s.label}</Chip>
                  ))}
                  {c.extraSkills > 0 && (
                    <span className="font-mono text-[12px] text-cockpit-faint">
                      +{c.extraSkills}
                    </span>
                  )}
                </div>

                {/* Completeness as the bar — that is what helps scan a pool.
                    Evidence as a mark beside it: a chip when something was
                    checked, a quiet dash when nothing was. A red 0% on nine
                    rows in ten is noise; "ohne Beleg" is information. */}
                <div className="flex items-center justify-end gap-2">
                  <span className="h-[5px] w-10 overflow-hidden rounded-full bg-[#26281f]">
                    <span
                      className={cn('block h-full rounded-full', TONE_BAR[tone])}
                      style={{ width: `${Math.max(0, Math.min(100, c.completeness))}%` }}
                    />
                  </span>
                  <span className={cn('w-9 text-right font-mono text-[13px]', TONE_TEXT[tone])}>
                    {c.completeness}%
                  </span>
                  {c.verification > 0 ? (
                    <span
                      title={t('{pct}% der Schlüsselfelder sind gegen eine Quelle geprüft', { pct: c.verification })}
                      className="w-[4.5rem] shrink-0 rounded border border-mint-700 bg-mint-800/40 px-1.5 text-center font-mono text-[11px] leading-5 text-mint-400"
                    >
                      {c.verification}% {t('Beleg')}
                    </span>
                  ) : (
                    <span
                      title={t('Kein Feld dieses Profils ist gegen eine Quelle geprüft — importiert, nicht verifiziert')}
                      className="w-[4.5rem] shrink-0 text-center font-mono text-[11px] leading-5 text-cockpit-faint"
                    >
                      {t('ohne Beleg')}
                    </span>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </section>

      {selected && (
        <CandidateDrawer
          candidate={selected}
          onClose={closeDrawer}
          onPipelineChanged={onPipelineChanged}
          onErased={() => {
            closeDrawer()
            setRefreshKey((k) => k + 1)
          }}
          onSaved={(updated) => {
            setSelected(toCandidate(updated)) // reflect the edit in the open drawer
            setRefreshKey((k) => k + 1) // and refresh the underlying list
          }}
        />
      )}

      {uploadOpen && (
        <CvUploadModal
          onClose={() => setUploadOpen(false)}
          onCreated={() => setRefreshKey((k) => k + 1)}
        />
      )}

      {newOpen && (
        <NewCandidate
          onClose={() => setNewOpen(false)}
          onCreated={() => setRefreshKey((k) => k + 1)}
        />
      )}
    </div>
  )
}

/** The counts above the pool. ELI-108: no pool-average completeness — it
 *  told a recruiter nothing; the per-candidate column stays. */
export function PoolStats({
  all,
  rows,
  truncated,
  poolTotal,
  byRelevance,
  skillOptions,
  withEvidence,
}: {
  all: readonly unknown[]
  rows: readonly unknown[]
  truncated: boolean
  poolTotal: number
  byRelevance: boolean
  skillOptions: readonly unknown[]
  withEvidence: number
}) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2 font-mono text-[13px] text-cockpit-faint">
      <span>
        <span className="text-cockpit-text">{all.length}</span> {t('Kandidaten')}
        {truncated && (
          <span
            className="text-gold-300"
            title={t('Suche und Filter laufen im Browser über die geladenen Zeilen — der Rest ist hier nicht auffindbar.')}
          >
            {' '}
            {t('von {n} geladen', { n: poolTotal })}
          </span>
        )}
      </span>
      <span>
        <span className="text-cockpit-text">{rows.length}</span> {t('angezeigt')}
        {byRelevance && rows.length > 1 && t(' · nach Relevanz')}
      </span>
      <span>
        <span className="text-cockpit-text">{skillOptions.length}</span>{' '}
        {t('Technologien')}
      </span>
      <span
        title={t('Profile, bei denen mindestens ein Feld gegen eine Quelle geprüft ist — heute kommt das aus dem CV-Import.')}
        className="cursor-help"
      >
        <span
          className={
            withEvidence > 0 ? 'text-cockpit-text' : 'text-cockpit-faint'
          }
        >
          {withEvidence}
        </span>{' '}
        {t('mit Beleg')}
      </span>
    </div>
  )
}
