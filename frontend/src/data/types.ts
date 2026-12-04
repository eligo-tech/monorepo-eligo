// Domain types for the Eligo Labs mockup.
// These intentionally mirror the backend canonical model (candidate / job /
// application / match) so the mock data can later be swapped for live API calls.

export type SkillTone = 'purple' | 'coral' | 'mint' | 'sky' | 'neutral'

export interface Skill {
  label: string
  tone: SkillTone
}

export interface Experience {
  company: string
  title: string
  period: string
  location: string
}

/** One role on the CV timeline: header + achievement highlights. */
export interface RoleEntry {
  title: string
  company: string
  location?: string
  /** Joined for reading: "Mar 2019 – Jun 2021". */
  period?: string
  /** The source's own date strings, kept beside the joined `period` because
   *  the chart has to measure them and `period` cannot be taken apart again
   *  — "2019 – 2021" and "Jan 2019 – Dez 2021" join to one dash either way,
   *  and the chart needs to know which precision it was given. */
  start?: string
  end?: string
  highlights: string[]
}

export interface EducationEntry {
  degree: string
  institution?: string
  location?: string
  period?: string
}

/** Extended profile (aiFind field set) shown in the full candidate dossier. */
export interface CandidateProfile {
  firstName?: string
  lastName?: string
  sex?: string
  namePrefix?: string
  dateOfBirth?: string
  street?: string
  postalCode?: string
  city?: string
  country?: string
  linkedinUrl?: string
  xingUrl?: string
  industries: string[]
  /** What the source called it. */
  employmentType?: string
  /** festanstellung | freelance | beides — the decidable form. */
  employmentForm?: string
  willingToRelocate?: string
  noticePeriod?: string
  availability?: string
  totalYearsExperience?: string
  currentSalary?: number | null
  salaryExpectation?: number | null
  /** The floor named in the Qualifikationsgespräch — the wish alone cannot
   *  say whether a mandate's band works. */
  salaryMinimum?: number | null
  salaryCurrency?: string
  availabilityWeeks?: number | null
  workPermit?: string
  languages: string[]
  /** structured CV history (dates + highlights) */
  roles: RoleEntry[]
  education: EducationEntry[]
  motivation?: string
  /** The recruiter's own summary of the conversation. */
  profileSummary?: string
  /** "Schwerpunkte" — what the person is known for, as items. */
  focusAreas: string[]
  /** "Technisches Know-how" in prose. Separate from `allSkills`, which is
   *  the token list the deterministic Muss-Kriterien are checked against. */
  technicalProfile?: string
  /** "Mi/Do ab 11 Uhr" — what a round gets booked against. */
  interviewAvailability?: string
  /** Where else they are in process: timing risk and sales signal. */
  otherProcesses?: string
  /** The companies behind that. */
  otherProcessCompanies: string[]
  /** "Weitere relevante Punkte" — the open tail of the conversation. */
  otherNotes?: string
  source?: string
  /** all skills (the table only shows the first two) */
  allSkills: string[]
}

export interface Candidate {
  id: string
  name: string
  initials: string
  /** avatar background tone */
  avatar: string
  email: string
  phone: string
  linkedin?: boolean
  /** real LinkedIn profile URL, when known */
  linkedinUrl?: string
  /** ISO timestamp the record was created (date of arrival) */
  createdAt?: string
  currentTitle: string
  currentCompany: string
  tenure: string
  /** number of additional roles beyond the current one */
  extraRoles: number
  skills: Skill[]
  extraSkills: number
  location: string
  /** 0-100 — how much of the profile is verified against a real source */
  /** 0-100: share of key fields with EVIDENCE behind them. 0 means nothing
   *  was ever checked against a source — which is the true answer for an
   *  imported record, not a missing number. */
  verification: number
  /** 0-100: share of key fields that have a value at all. */
  completeness: number
  /** ELI-104: a CV file is stored. Undefined when the source did not say
   *  (only the list asks) — never read that as "no CV". */
  hasCv?: boolean
  aiSummary: string
  stats: { avgTenure: string; current: string; total: string }
  experience: Experience[]
  /** extended fields for the full dossier view (live candidates only) */
  profile?: CandidateProfile
}

export type MatchStrength = 'very-strong' | 'strong' | 'moderate' | 'weak'

export interface MatchReason {
  title: string
  strength: MatchStrength
  detail: string
}

/** A single card on the pipeline (Kanban) board. */
export interface PipelineCard {
  id: string
  name: string
  initials: string
  avatar: string
  title: string
  location: string
  company: string
  sla: string
  linkedin?: boolean
}

export interface PipelineColumn {
  id: string
  title: string
  dotColor: string
  cards: PipelineCard[]
}

export interface FunnelStage {
  label: string
  value: number
}

export interface DwellStage {
  label: string
  /** relative bar height 0-1 */
  height: number
  caption: string
}