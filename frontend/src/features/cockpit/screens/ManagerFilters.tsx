// ELI-67: the Manager list's exact filters — Kontakt · Bereich · Bundesland.
//
// "Alle Manager ohne Notiz die letzten 6 Monate · aus dem Bereich IT · aus
// Unternehmen in Bayern · mit / ohne Kontakt." Each choice becomes a query
// parameter the SERVER applies (`GET /managers`, `filters.py`): plain
// predicates, no model. Kontakt reads "Letzter Kontakt" — the date on the
// row; a "Nicht erreicht" call or a note to self does not move it.
// Bereich matches role title and department: the chips are fixed synonym
// lists on the server, the text field is a whole word up to three letters
// ("IT" never finds "Mitarbeiter") and a substring beyond.
// Bundesland is read from the PLZ (the manager's, else their company's);
// Österreich / Schweiz from the country. Without a PLZ nobody matches a Land,
// and the bar says how many that left out.

import { t } from '@/i18n'

import { X } from 'lucide-react'
import { cn } from '@/lib/cn'
import { FIELD } from '../ui/forms'

export type ContactChoice = '' | 'with' | 'none' | 'since3' | 'since6' | 'since12'
export type AreaGroup = '' | 'it' | 'hr' | 'vertrieb' | 'finanzen' | 'einkauf'

export interface ManagerFilters {
  contact: ContactChoice
  /** Free text "Bereich/Rolle". */
  area: string
  areaGroup: AreaGroup
  /** A Bundesland code (BY, NW, …), 'AT', 'CH', or '' for all. */
  land: string
}

export const EMPTY_MANAGER_FILTERS: ManagerFilters = { contact: '', area: '', areaGroup: '', land: '' }

/** The sixteen states by their ISO 3166-2:DE code — proper names, shown as
 *  they are in both languages. Same codes as `common/bundesland.py`. */
const LAENDER: Record<string, string> = {
  BW: 'Baden-Württemberg',
  BY: 'Bayern',
  BE: 'Berlin',
  BB: 'Brandenburg',
  HB: 'Bremen',
  HH: 'Hamburg',
  HE: 'Hessen',
  MV: 'Mecklenburg-Vorpommern',
  NI: 'Niedersachsen',
  NW: 'Nordrhein-Westfalen',
  RP: 'Rheinland-Pfalz',
  SL: 'Saarland',
  SN: 'Sachsen',
  ST: 'Sachsen-Anhalt',
  SH: 'Schleswig-Holstein',
  TH: 'Thüringen',
}

const SINCE_MONTHS: Partial<Record<ContactChoice, number>> = { since3: 3, since6: 6, since12: 12 }

/** `today` minus `months`, as a local calendar date (YYYY-MM-DD), clamped to
 *  the month's last day: 31 May − 3 months is 28 February. */
function monthsBack(today: Date, months: number): string {
  const y = today.getFullYear()
  const m = today.getMonth() - months
  const last = new Date(y, m + 1, 0).getDate()
  const d = new Date(y, m, Math.min(today.getDate(), last))
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/** The query parameters for `GET /managers`. */
export function managerFilterParams(f: ManagerFilters, today: Date = new Date()): URLSearchParams {
  const p = new URLSearchParams()
  if (f.contact === 'with' || f.contact === 'none') p.set('contacted', f.contact)
  const months = SINCE_MONTHS[f.contact]
  if (months) p.set('no_contact_since', monthsBack(today, months))
  if (f.area.trim()) p.set('area', f.area.trim())
  if (f.areaGroup) p.set('area_group', f.areaGroup)
  if (f.land) p.set('land', f.land)
  return p
}

export function activeFilterCount(f: ManagerFilters): number {
  return [f.contact, f.area.trim(), f.areaGroup, f.land].filter(Boolean).length
}

const chipClass = (on: boolean) =>
  cn(
    'rounded-lg border px-2.5 py-1.5 font-mono text-[12px] transition-colors',
    on
      ? 'border-cockpit-edge bg-white/[0.06] text-cockpit-text'
      : 'border-cockpit-line text-cockpit-faint hover:text-cockpit-dim',
  )

export function ManagerFilterBar({
  value,
  onChange,
  landUnknown,
}: {
  value: ManagerFilters
  onChange: (next: ManagerFilters) => void
  /** From `X-Land-Unknown-Count` while a Land is chosen; null otherwise. */
  landUnknown: number | null
}) {
  const set = (patch: Partial<ManagerFilters>) => onChange({ ...value, ...patch })
  const contactOptions: { value: ContactChoice; label: string }[] = [
    { value: '', label: t('Alle') },
    { value: 'with', label: t('Mit Kontakt') },
    { value: 'none', label: t('Ohne Kontakt') },
    { value: 'since3', label: t('Kein Kontakt seit 3 Monaten') },
    { value: 'since6', label: t('Kein Kontakt seit 6 Monaten') },
    { value: 'since12', label: t('Kein Kontakt seit 12 Monaten') },
  ]
  const areaChips: { value: Exclude<AreaGroup, ''>; label: string }[] = [
    { value: 'it', label: t('IT') },
    { value: 'hr', label: t('HR') },
    { value: 'vertrieb', label: t('Vertrieb') },
    { value: 'finanzen', label: t('Finanzen') },
    { value: 'einkauf', label: t('Einkauf') },
  ]
  const active = activeFilterCount(value)

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('Kontakt')}>
        <span className="mr-1 font-mono text-[12px] text-cockpit-faint">{t('Kontakt')}</span>
        {contactOptions.map((o) => (
          <button
            key={o.value || 'all'}
            type="button"
            onClick={() => set({ contact: o.value })}
            aria-pressed={value.contact === o.value}
            title={o.value ? t('Nach „Letzter Kontakt“ — „Nicht erreicht“ und Notizen zählen nicht') : undefined}
            className={chipClass(value.contact === o.value)}
          >
            {o.label}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('Bereich')}>
        <span className="mr-1 font-mono text-[12px] text-cockpit-faint">{t('Bereich')}</span>
        {areaChips.map((o) => (
          <button
            key={o.value}
            type="button"
            onClick={() => set({ areaGroup: value.areaGroup === o.value ? '' : o.value })}
            aria-pressed={value.areaGroup === o.value}
            className={chipClass(value.areaGroup === o.value)}
          >
            {o.label}
          </button>
        ))}
        <input
          className={cn(FIELD, 'w-auto min-w-[12rem] py-1.5 text-[13px]')}
          placeholder={t('Bereich/Rolle, z. B. Einkauf')}
          aria-label={t('Bereich/Rolle')}
          value={value.area}
          onChange={(e) => set({ area: e.target.value })}
        />
        <label className="ml-2 flex items-center gap-2 font-mono text-[12px] text-cockpit-faint">
          {t('Bundesland')}
          <select
            value={value.land}
            onChange={(e) => set({ land: e.target.value })}
            className={cn(FIELD, 'w-auto min-w-[160px] py-1.5 text-[13px]')}
            aria-label={t('Bundesland')}
          >
            <option value="">{t('Alle')}</option>
            {Object.entries(LAENDER).map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
            <option value="AT">{t('Österreich')}</option>
            <option value="CH">{t('Schweiz')}</option>
          </select>
        </label>
      </div>

      {active > 0 && (
        <div className="flex flex-wrap items-center gap-3 font-mono text-[12px] text-cockpit-faint">
          {value.land && landUnknown !== null && landUnknown > 0 && (
            <span title={t('Weder beim Kontakt noch beim Unternehmen ist eine PLZ oder ein Land hinterlegt.')}>
              {t('{n} ohne PLZ nicht zugeordnet', { n: String(landUnknown) })}
            </span>
          )}
          <button
            type="button"
            onClick={() => onChange(EMPTY_MANAGER_FILTERS)}
            className="flex items-center gap-1 text-mint-300 transition-colors hover:text-cockpit-text"
          >
            <X className="h-3.5 w-3.5" />
            {t('Filter zurücksetzen')}
          </button>
        </div>
      )}
    </div>
  )
}
