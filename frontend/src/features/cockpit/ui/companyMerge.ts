// ELI-79: the pure halves of "Mit anderem Unternehmen zusammenführen" and the
// "Personalberatung" switch on the company page — what the preview says and
// what the switch offers. `screens/CompanyMerge.tsx` fetches and draws.

import { t } from '@/i18n'
import type { CompanyAgencyDTO, CompanyMergePreviewDTO, CompanyOverviewRowDTO } from '@/api/types'

/** The companies a duplicate may be merged into: any other one here. */
export function mergeTargets(rows: readonly CompanyOverviewRowDTO[], sourceId: string): CompanyOverviewRowDTO[] {
  return rows.filter((r) => r.id !== sourceId)
}

const FILL_LABEL: Record<string, () => string> = {
  domain: () => t('Website'),
  industry: () => t('Branche'),
  location: () => t('Ort'),
  impressum: () => t('Impressum'),
  is_agency: () => t('Personalberatung'),
  framework_contract: () => t('Rahmenvertrag'),
}

/** One line per thing that moves, in the order a person checks them;
 *  nothing for a count of zero. */
export function mergeLines(p: CompanyMergePreviewDTO): string[] {
  const counted: [number, string][] = [
    [p.managers, t('Manager: {n}', { n: String(p.managers) })],
    [p.leads, t('Leads: {n}', { n: String(p.leads) })],
    [p.mandates, t('Mandate: {n}', { n: String(p.mandates) })],
    [p.market_links, t('Markt-Verknüpfungen: {n}', { n: String(p.market_links) })],
    [p.notes, t('Notizen: {n} (bleiben bei der Person)', { n: String(p.notes) })],
    [p.follow_ups, t('Wiedervorlagen: {n} (bleiben bei der Person)', { n: String(p.follow_ups) })],
  ]
  const lines = counted.filter(([n]) => n > 0).map(([, line]) => line)
  if (p.fills.length > 0)
    lines.push(t('Ergänzt fehlende Angaben: {fields}', { fields: p.fills.map((f) => FILL_LABEL[f]?.() ?? f).join(', ') }))
  if (p.status_carried) lines.push(t('Übernimmt den Status Lead/Kunde'))
  return lines
}

export interface AgencyView {
  /** What the page says now. */
  isAgency: boolean
  /** Set by a person here, not Markt's name rule. */
  corrected: boolean
  /** The value the switch sets. */
  next: boolean
}

/** Markt's name rule, unless this workspace corrected it. */
export function agencyView(agency: CompanyAgencyDTO | null | undefined): AgencyView {
  const markt = agency?.markt ?? false
  const override = agency?.override ?? null
  const isAgency = override ?? markt
  return { isAgency, corrected: override !== null, next: !isAgency }
}
