// Backend DTOs — mirror the FastAPI response_model schemas under /api/v1.
// Captured from live responses; keep in sync with backend/app/domain/*/schemas.py.

/** ELI-52: one hit of the command bar's search — a pointer to a record of
 *  this workspace, never its contact data. */
export interface SearchHitDTO {
  id: string
  label: string
  subtitle: string | null
}

export interface SearchResultsDTO {
  candidates: SearchHitDTO[]
  jobs: SearchHitDTO[]
  companies: SearchHitDTO[]
  contacts: (SearchHitDTO & { kind: 'lead' | 'manager' })[]
}

/** One structured role from the CV (dates + achievement highlights). Legacy
 *  rows may instead carry `{ company, years }`. */
export interface WorkRoleDTO {
  title?: string
  company?: string
  location?: string
  start_date?: string
  end_date?: string
  highlights?: string[]
  years?: number // legacy shape
}

export interface EducationDTO {
  degree?: string
  institution?: string
  location?: string
  start_date?: string
  end_date?: string
}

export interface CandidateDTO {
  id: string
  tenant_id: string
  full_name: string
  /** ELI-32: marked "Nicht mehr kontaktieren" — when, and why (a code). */
  do_not_contact_at?: string | null
  do_not_contact_reason?: string | null
  email: string
  phone: string | null
  current_title: string | null
  current_company: string | null
  location: string | null
  skills: string[]
  work_history: WorkRoleDTO[]
  salary_expectation: number | null
  salary_currency: string
  availability_weeks: number | null
  work_permit: string
  merged_identities: string[]
  verification_score: number
  /** Share of key fields that merely have a value. */
  completeness_score?: number // 0..1
  /** ELI-104: a CV is stored. Only the list fills it; null/absent = not asked. */
  has_cv?: boolean | null
  created_at: string
  updated_at: string

  // Extended profile (aiFind field set) — all optional/nullable.
  first_name?: string | null
  last_name?: string | null
  sex?: string | null
  name_prefix?: string | null
  date_of_birth?: string | null
  street?: string | null
  postal_code?: string | null
  city?: string | null
  country?: string | null
  linkedin_url?: string | null
  xing_url?: string | null
  /** Every industry worked in — the document asks for "Branchen", plural. */
  industries?: string[] | null
  /** What the source called it ("Permanent", "Contract, Permanent"). */
  employment_type?: string | null
  /** The decidable form a filter can read. Null when nobody established it. */
  employment_form?: EmploymentForm | null
  willing_to_relocate?: string | null
  notice_period?: string | null
  availability?: string | null
  total_years_experience?: string | null
  current_salary?: number | null
  /** The floor the candidate named in the Qualifikationsgespräch;
   *  `salary_expectation` is the wish. Only the pair says whether a band works. */
  salary_minimum?: number | null
  /** The recruiter's summary of the conversation — holds across mandates. */
  profile_summary?: string | null
  /** "Schwerpunkte" — what the person is known for, as items. */
  focus_areas?: string[] | null
  /** "Technisches Know-how" in prose, qualifiers kept. Deliberately not
   *  `skills`: that list is what the deterministic hard filters read. */
  technical_profile?: string | null
  /** "Mi/Do ab 11 Uhr" — needed when booking a round. */
  interview_availability?: string | null
  /** Where else they are in process, in the candidate's own words. */
  other_processes?: string | null
  /** The companies behind that — countable across the pool, unlike prose. */
  other_process_companies?: string[] | null
  /** "Weitere relevante Punkte" — the open tail of the conversation. */
  other_notes?: string | null
  languages?: string[] | null
  education?: EducationDTO[] | string[] | null
  working_experience?: string[] | null
  motivation?: string | null
  source?: string | null
}

/** PATCH body for a manual recruiter edit — every field optional; only the
 *  fields present are applied. Mirrors backend CandidateUpdate. */
/** POST /erasure/{candidates|managers}/{id}. */
export interface EraseBody {
  /** Typed by the admin; must match the record's name. */
  confirm_name: string
  reason: 'erasure' | 'objection'
  /** The day the person asked, YYYY-MM-DD. */
  requested_on: string
  /** ELI-32: e-mail the person a confirmation, to the address read before
   *  the erasure removes it. */
  send_confirmation?: boolean
}

/** ELI-32: what became of the confirmation the erasure was asked to send. */
export type ErasureConfirmation = 'sent' | 'failed' | 'not_configured' | 'no_email'

/** One handled erasure request. Names nobody. */
export interface ErasureRequestDTO {
  id: string
  subject_type: 'candidate' | 'manager'
  /** ELI-72: 'retention' — the daily job, 180 days after a candidate's "Löschen". */
  reason: 'erasure' | 'objection' | 'retention'
  requested_on: string
  created_at: string
  executed_by_name: string | null
  /** Rows removed per table, `receipts_blacked_out`, `suppressions_written`. */
  counts: Record<string, number>
  /** Blocks lifted since because the person came back. */
  lifted: number
  last_lifted_at: string | null
  last_lifted_by: string | null
  /** On the erase response only; null when no confirmation was asked for. */
  confirmation?: ErasureConfirmation | null
}

/** ELI-32: one person's "Nicht mehr kontaktieren" mark. */
export interface DoNotContactDTO {
  subject_type: 'candidate' | 'manager'
  id: string
  do_not_contact_at: string | null
  do_not_contact_reason: string | null
}

export interface CandidateUpdatePayload {
  /** The `updated_at` the editor was opened on. The server refuses the write
   *  with 409 if somebody else has committed one of the same fields since;
   *  omitting it means "write regardless", which is what the force-save path
   *  and every non-interactive caller do. */
  base_updated_at?: string
  full_name?: string
  email?: string | null
  phone?: string | null
  current_title?: string | null
  current_company?: string | null
  location?: string | null
  first_name?: string | null
  last_name?: string | null
  sex?: string | null
  name_prefix?: string | null
  date_of_birth?: string | null
  street?: string | null
  postal_code?: string | null
  city?: string | null
  country?: string | null
  linkedin_url?: string | null
  xing_url?: string | null
  industries?: string[]
  employment_type?: string | null
  employment_form?: EmploymentForm | null
  willing_to_relocate?: string | null
  notice_period?: string | null
  availability?: string | null
  total_years_experience?: string | null
  current_salary?: number | null
  salary_expectation?: number | null
  salary_minimum?: number | null
  profile_summary?: string | null
  /** "Schwerpunkte" — what the person is known for, as items. */
  focus_areas?: string[]
  /** "Technisches Know-how" in prose. Separate from `skills`. */
  technical_profile?: string | null
  interview_availability?: string | null
  other_processes?: string | null
  other_process_companies?: string[]
  /** "Weitere relevante Punkte", one per line. */
  other_notes?: string | null
  salary_currency?: string
  work_permit?: string
  source?: string | null
  motivation?: string | null
  skills?: string[]
  languages?: string[]
  education?: EducationDTO[]
  work_history?: WorkRoleDTO[]
  /** Setting the address of someone erased here is refused (409) unless they
   *  came back of their own accord. */
  override_suppression?: boolean
}

export interface CriteriaSuggestionDTO {
  skill: string
  /** Why it is proposed — "Der Titel nennt »Java«". */
  evidence: string
  /** How many of this workspace's candidates carry it. A criterion nobody
   *  has filters everyone out, so the number is part of the offer. */
  candidates: number
}

export interface JobDTO {
  id: string
  tenant_id: string
  title: string
  client_company_id: string
  /** The Ansprechpartner at the client — who briefed the mandate and who
   *  gets the shortlist. Null while nobody has been recorded. */
  manager_id?: string | null
  location: string | null
  location_radius_km: number | null
  must_have_skills: string[]
  required_certifications: string[]
  requires_work_permit: boolean
  salary_min: number | null
  salary_max: number | null
  salary_currency: string
  /** `active` or `inactive` (ELI-7). Inactive is final — see `ui/jobStatus`.
   *  A backend that has not deployed yet may still say `open`/`closed`, which
   *  is why nothing compares this against a literal. */
  status: string
  /** Set when this mandate was created as a copy of another one. */
  copied_from_job_id?: string | null
  created_at: string
  updated_at: string
  /** ELI-83 "Angelegt von": who brought the mandate in — set by the system at
   *  creation, never edited; null when unknown (an import, an older row). */
  created_by_user_id?: string | null
  created_by_name?: string | null
  /** Briefing points with no other column (ELI-47). Optional: a backend
   *  that has not deployed yet does not send them. */
  tasks?: string | null
  nice_to_have_skills?: string[]
  start_date?: string | null
  team_size?: string | null
  interview_process?: string | null
  vacancy_reason?: string | null
  /** Which of the ten briefing points are geklärt — decided by the backend
   *  (`jobs/briefing.py`), never recomputed here. */
  briefing?: BriefingScoreDTO
}

/** "7 von 10 Punkten geklärt" and what is still open, as point keys in the
 *  briefing's order (`tasks` · `must_have` · … · `vacancy_reason`). */
export interface BriefingScoreDTO {
  done: number
  total: number
  missing: string[]
}

export interface CompanyDTO {
  id: string
  tenant_id: string
  name: string
  domain: string | null
  industry: string | null
  location: string | null
  is_client: boolean
  source: string | null
  bd_signals: Record<string, unknown>
  created_at: string
  updated_at: string
}

/**
 * A company in the SHARED information hub — the market corpus, not the CRM.
 *
 * Carries no `tenant_id`: public facts are identical for every workspace, so
 * they are stored once. What a tenant makes of a corpus company (`tracked`,
 * and the link row behind it) is the tenant-scoped part.
 *
 * `resolution_basis` is which rung of the deterministic identity ladder matched
 * (vat > register > domain > name_place). Surfaced in the UI because an identity
 * proven by VAT id is a different claim from one assumed from name + postcode.
 */
export interface HubCompanyDTO {
  id: string
  name: string
  normalized_name: string
  legal_form: string | null
  dedupe_key: string
  resolution_basis: 'vat' | 'register' | 'domain' | 'name_place'
  website_domain: string | null
  street: string | null
  postal_code: string | null
  city: string | null
  region: string | null
  country: string | null
  latitude: number | null
  longitude: number | null
  register_court: string | null
  register_number: string | null
  vat_id: string | null
  vat_verified_at: string | null
  industry: string | null
  /** The company NAME looks like a person's — a sole trader. A screen, not a verdict. */
  suspected_natural_person: boolean
  source: string
  open_postings_count: number
  bd_signals: Record<string, unknown>
  first_seen_at: string
  last_seen_at: string
  created_at: string
  updated_at: string
  /** Whether THIS workspace has an overlay row for this corpus company. */
  tracked: boolean
}

/** One filter option and how many active postings carry it. */
export interface FacetValueDTO {
  value: string
  count: number
}

/** Filter options, derived from the corpus so none of them return nothing. */
export interface HubFacetsDTO {
  regions: FacetValueDTO[]
  berufsfelder: FacetValueDTO[]
  /** Job families — only "tech" today (open vacancies, not ads). */
  families?: FacetValueDTO[]
  /** Open ads not yet labelled by the nightly backfill. */
  families_pending?: number
  /** ELI-54: hiring employers with a known headcount; absent in an older snapshot. */
  headcount?: HeadcountCoverageDTO | null
}

/** ELI-54: how many hiring employers have a headcount, and whether Markt offers the filter (≥ 30 %). */
export interface HeadcountCoverageDTO {
  employers: number
  known: number
  coverage: number
  filter_available: boolean
  /** Employers per bucket; a range counts in every bucket it overlaps. */
  buckets: FacetValueDTO[]
}

/** ELI-54: an employer's headcount and the evidence it rests on. */
export interface HeadcountDTO {
  min: number
  /** null = open-ended ("über 500"). */
  max: number | null
  source: string | null
  source_ref: string | null
  evidence: string | null
  as_of: string | null
}

/** Corpus-wide totals, counted in the database rather than over a page. */
export interface HubCorpusStatsDTO {
  companies: number
  /** Distinct employers after collapsing one-row-per-site fragmentation. */
  employers: number
  suspected_personal_data: number
  hiring: number
  open_postings: number
  cities: number
  unverified_identity: number
  sources: number
  last_ingest_at: string | null
}

/** One employer in a search result — a rollup across sites, not a corpus row. */
export interface HubEmployerHitDTO {
  normalized_name: string
  name: string
  /** How many corpus rows (branches/sites) this employer collapses into. */
  sites: number
  open_roles: number
  cities: string[]
  city_count: number
  resolution_basis: 'vat' | 'register' | 'domain' | 'name_place'
  suspected_natural_person: boolean
  website_domain: string | null
  hub_company_ids: string[]
  /** ELI-54: headcount, null when unknown. */
  headcount?: HeadcountDTO | null
  /** The roles that justify the hit — the answer carries its own evidence. */
  matching_roles: HubJobPostingDTO[]
  tracked: boolean
}

/**
 * A standing market question belonging to this workspace.
 *
 * Two jobs: re-run it against the corpus, and — because `crawl_enabled` puts it
 * in the nightly job's directive union — deepen the corpus where this workspace
 * actually recruits. Saving one crawls nothing; the scheduled job acts on it.
 */
/** One page of employer results. */
export interface HubSearchPageDTO {
  items: HubEmployerHitDTO[]
  /** Employers matching the query in total — not just on this page. */
  total: number
  /** Pass back as `cursor` for the next page; null means this was the last. */
  next_cursor: string | null
  /** Words the server re-spelled because the typed ones reached almost
   *  nothing. Shown, never applied silently. */
  corrections: QueryCorrectionDTO[]
  /** ELI-54: with a headcount filter, the employers it hid for unknown size. */
  unknown_size?: number | null
}

export interface QueryCorrectionDTO {
  from: string
  to: string
}

/** One ad taken from Markt as a lead job (ELI-22). */
export interface AdoptPostingResultDTO {
  posting_id: string
  created: boolean
  job_id: string | null
  company_id: string | null
  /** "agency" | "not_found" when the ad was not taken. */
  skipped: string | null
}

export interface AdoptPostingsResultDTO {
  created: number
  existing: number
  skipped: number
  results: AdoptPostingResultDTO[]
}

/** What the corpus→CRM crossing produced. */
export interface AdoptResultDTO {
  company_id: string
  company_name: string
  hub_company_id: string
  manager_id: string | null
  /** True when the captured contact owes a GDPR Art. 14 notification. */
  art14_outstanding: boolean
}

/** A hiring manager — the person a mandate belongs to. Tenant-scoped only. */
/** ELI-46: Mobil · Durchwahl · Zentrale · Sonstige. */
export type PhoneKind = 'mobile' | 'direct' | 'switchboard' | 'other'

export interface ManagerPhoneDTO {
  number: string
  kind: PhoneKind | string
  is_primary: boolean
}

/** ELI-66: why a lead was removed — a code; the label is the UI's. */
export type RemoveReason = 'agency' | 'not_relevant' | 'other'

export interface ManagerDTO {
  id: string
  company_id: string
  full_name: string
  first_name: string | null
  last_name: string | null
  role_title: string | null
  department: string | null
  email: string | null
  /** The primary number (ELI-46) — what the Leads list and calls dial. */
  phone: string | null
  /** ELI-46: every number, the primary first. */
  phones?: ManagerPhoneDTO[]
  linkedin_url: string | null
  xing_url?: string | null
  facebook_url?: string | null
  /** Where this person's data came from — decides the Art. 14 obligation. */
  source: string
  source_detail: string | null
  art14_notified_at: string | null
  /** Derived server-side: a notice is owed and has not been sent. */
  art14_outstanding: boolean
  notes: string | null
  status: string
  /** ELI-23: "bus_dev" (a lead) | "manager". */
  stage?: string
  /** ELI-32: marked "Nicht mehr kontaktieren" — when, and why (a code). */
  do_not_contact_at?: string | null
  do_not_contact_reason?: string | null
  /** ELI-60: a lead with "Kein Interesse" since then — off the Leads list. */
  no_interest_at?: string | null
  /** ELI-66: removed by hand — why; null with a date = "Kein Interesse" from a call. */
  removed_reason?: RemoveReason | null
  /** ELI-66: the recruiter's words with "Sonstiges". */
  removed_note?: string | null
  /** ELI-65: the job a lead entered by hand ("+ Lead") is about. */
  lead_job_title?: string | null
  /** ELI-65: entered by hand, not taken from Markt. */
  manual_lead?: boolean
  created_at: string
  /** ELI-69: "Angelegt von" — the account that added it, as named then; null = unknown. */
  created_by_user_id?: string | null
  created_by_name?: string | null
  /** "MNGR197" — the reference a recruiter reads out on a call. */
  external_code?: string | null
  street?: string | null
  postal_code?: string | null
  city?: string | null
  country?: string | null
  /** What the person is open to — "Looks for: Contract". */
  looks_for?: string | null
  skills?: string[]
  tags?: string[]
  last_contact_at?: string | null
  /** Present only on the single-manager read; the list does not pay for them. */
  /** Contacts in this workspace sharing this e-mail. 1 = unique. */
  duplicate_count?: number
  job_count?: number
  open_job_count?: number
  note_count?: number
}

export interface ManagerInteractionDTO {
  id: string
  manager_id: string
  candidate_id: string | null
  job_id: string | null
  interaction_type: string
  occurred_at: string
  summary: string | null
  external_source?: string | null
  /** ELI-22 call outcome (`not_reached`, `call_back`, …), on calls only. */
  outcome?: string | null
}

export interface SavedSearchDTO {
  id: string
  tenant_id: string
  label: string
  q: string | null
  city: string | null
  regions: string[]
  berufsfelder: string[]
  radius_km: number | null
  min_roles: number
  crawl_enabled: boolean
  last_crawled_at: string | null
  last_result_count: number | null
  created_at: string
  updated_at: string
}

/** One workspace's relationship to a corpus company — the tenant boundary. */
export interface HubCompanyLinkDTO {
  id: string
  tenant_id: string
  hub_company_id: string
  /** The tenant's own CRM company row, once adopted. */
  company_id: string | null
  relationship: 'watching' | 'prospect' | 'client' | 'ignored'
  note: string | null
  created_at: string
  updated_at: string
}

/** One external posting in the hub — a market signal, never a client mandate. */
export interface HubJobPostingDTO {
  id: string
  hub_company_id: string
  observation_id: string | null
  title: string
  /** Full ad text. NULL until the nightly job has fetched it for this posting. */
  description: string | null
  /** The words that made this role match — present only when the term is in
   *  the ad body and not the title, i.e. only when the hit needs explaining. */
  match_snippet?: string | null
  occupation: string | null
  /** Coarse occupational field — stamped from the crawl shard, not the record. */
  berufsfeld: string | null
  /** Bundesland from the record's own address. */
  region: string | null
  employment_type: string | null
  location_text: string | null
  postal_code: string | null
  city: string | null
  country: string | null
  latitude: number | null
  longitude: number | null
  remote_possible: boolean | null
  salary_min: number | null
  salary_max: number | null
  salary_currency: string | null
  posted_at: string | null
  expires_at: string | null
  source: string
  /** The EMPLOYER's own ad, when the source supplies one. Often absent. */
  source_url: string | null
  /** The source's own page, derived server-side from the reference number. */
  detail_url: string | null
  external_id: string
  first_seen_at: string
  last_seen_at: string
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface ApplicationDTO {
  id: string
  tenant_id: string
  candidate_id: string
  job_id: string
  status: string
  stage: string
  notes: string | null
  history: { at: string; event: string }[]
  created_at: string
  updated_at: string
}

export interface BoardColumnDTO {
  stage: string
  label: string
  applications: ApplicationDTO[]
}

export interface PipelineBoardDTO {
  columns: BoardColumnDTO[]
}

export type BackendStrength = 'strong' | 'moderate' | 'weak'

export interface MatchReasonDTO {
  title: string
  strength: BackendStrength
  evidence: string
}

export interface MatchResultDTO {
  candidate_id: string
  job_id: string
  passed_hard_filters: boolean
  hard_filter_failures: string[]
  score: number // 0..1
  strength: BackendStrength
  reasons: MatchReasonDTO[]
  ranker: string
}

export interface FunnelStageDTO {
  key: string
  label: string
  count: number
}

export interface DwellStageDTO {
  key: string
  label: string
  avg_days: number
  count: number
}

export interface ReportingSummaryDTO {
  total_candidates: number
  open_jobs: number
  total_applications: number
  placements: number
  avg_verification: number
}

export interface ReportingOverviewDTO {
  funnel: FunnelStageDTO[]
  dwell: DwellStageDTO[]
  summary: ReportingSummaryDTO
}

export interface CVFieldDTO {
  field: string
  label: string
  value: string
  confidence: number // 0..1
  needs_review: boolean
  /** The verbatim sentence the value was read from (Zeugnis/Zertifikat).
   *  The server drops any proposal whose sentence is not in the document. */
  evidence?: string | null
  /** A reading of the text rather than something it states — the grade
   *  decoded from Zeugnissprache. Never pre-ticked. */
  interpretation?: boolean
}

export interface CVExtractionResultDTO {
  document_name: string
  fields: CVFieldDTO[]
  review_items: string[]
  notes: string[]
  candidate_id: string | null
  text_chars: number
  /** Transcripts: how much of the text was read. Below `text_chars`, only the start was. */
  read_chars?: number | null
  /** The extracted address belongs to someone erased here: the day they asked. */
  suppressed_on?: string | null
}
/** The ad that names a contact, and the line that does. */
export interface ContactEvidenceDTO {
  posting_id: string
  posting_title: string
  /** Which public text named the person: the BA ad or the partner-board page. */
  origin: 'anzeige' | 'quelle'
  url: string | null
  posted_at: string | null
  is_active: boolean
  quote: string
}

/** A person a public job ad names as the contact. Nothing is stored until adopted. */
export interface ContactCandidateDTO {
  key: string
  full_name: string
  salutation: 'Frau' | 'Herr' | null
  first_name: string | null
  last_name: string
  role_title: string | null
  email: string | null
  phone: string | null
  /** Whether dialling reaches the person or the company's reception (ELI-22). */
  phone_kind?: 'direct' | 'switchboard' | null
  /** ELI-25: the recruiter's mobile, written beside the landline. */
  mobile?: string | null
  mention_count: number
  evidence: ContactEvidenceDTO[]
  /** Set when this workspace already holds the person as a manager. */
  manager_id: string | null
  /** ELI-60: that manager is a lead with "Kein Interesse" since then. */
  no_interest_at?: string | null
  /** ELI-66: removed by hand — why; null with a date = "Kein Interesse" from a call. */
  removed_reason?: RemoveReason | null
  /** ELI-25: "model" — proposed by the AI, checked word for word in the ad. */
  found_by?: 'rules' | 'model'
}

export interface CompanyContactsDTO {
  hub_company_id: string
  company_name: string
  company_id: string | null
  contacts: ContactCandidateDTO[]
  mailboxes: { email: string; mention_count: number }[]
  /** ELI-25: phone numbers / e-mails no recognised person claims. */
  unnamed?: UnnamedReachDTO[]
  /** ELI-30: the switchboard from the employer's own Impressum, if verified. */
  switchboard?: SwitchboardDTO | null
  postings_scanned: number
  postings_with_text: number
}

export interface UnnamedReachDTO {
  kind: 'phone' | 'email'
  value: string
  phone_kind: string | null
  mention_count: number
  quote: string
  url: string | null
  posting_title: string
}

/** One checklist step of a candidate's process — the tracker as data. */
export interface ProcessStepDTO {
  step_key: string
  label: string
  /** "appointment" (has a date/time) | "feedback" (pass/out) | "milestone". */
  kind: string
  /** Sort position within this process; the nine are spaced by ten. */
  position?: number
  /** True for a step this process added for itself. */
  custom?: boolean
  scheduled_at: string | null
  done_at: string | null
  /** "open" | "pass" | "out" — the tracker's uncoloured / green / red cell. */
  outcome: string
  note: string | null
}

/** The Kandidatenauswertung — one candidate measured against ONE mandate. */
export interface AssessmentDTO {
  /** Gesamtbewertung on the document's own scale, 0–10. */
  fit_score: number | null
  /** Kurzfazit, plus the paragraph that argues it. */
  verdict: string | null
  strengths: string[]
  risks: string[]
  /** Section C — written for the client's eyes, not internal notes. */
  client_summary: string | null
  technologies: string[]
  /** Provenance: "CV (Kurzversion) + Gesprächstranskript (18.09.2026)". */
  basis: string | null
  assessed_at: string | null
}

/** Section B of the Kandidatenauswertung: the PERSON, not the fit.
 *
 *  Carried on the process so a candidate's card opens with the summary
 *  already in hand. These are `candidates` columns mirrored read-only — the
 *  Gesprächszusammenfassung holds across every mandate they run on. */
export interface ProfileDTO {
  profile_summary: string | null
  /** "Schwerpunkte" — what the person is known for, as items. */
  focus_areas: string[]
  /** "Technisches Know-how" in prose. NOT `skills`, which the hard filters read. */
  technical_profile: string | null
  notice_period: string | null
  availability: string | null
  motivation: string | null
  interview_availability: string | null
  education: string[]
  /** "Weitere relevante Punkte", one per line. */
  other_notes: string | null
  other_processes: string | null
  other_process_companies: string[]
  salary_minimum: number | null
  salary_expectation: number | null
  current_salary: number | null
  salary_currency: string | null
}

export interface ProcessCandidateDTO {
  application_id: string
  candidate_id: string
  candidate_name: string
  stage: string
  /** ELI-64: the Honorar (€) entered on the Vertrag step. */
  fee_eur?: number | null
  presented_at: string | null
  next_appointment: string | null
  note: string | null
  steps: ProcessStepDTO[]
  /** Every step this process shows, in order: the nine-step template merged
   *  with what this process added, minus what it removed. Authoritative —
   *  the rows in `steps` exist only for steps someone has touched. */
  step_order?: string[]
  /** Null while nobody has assessed this candidate FOR THIS mandate. */
  assessment: AssessmentDTO | null
  /** The person's own summary — identical on every mandate they run on. */
  profile?: ProfileDTO
  /** Null when the figures to compare are not all there. */
  salary_fit: SalaryFitDTO | null
}

/** One mandate with every candidate running on it ("Laufende Prozesse"). */
export interface BriefingDTO {
  id: string
  /** Null when the briefing was written before a contact was recorded. */
  manager_id: string | null
  job_id: string | null
  candidate_id: string | null
  interaction_type: string
  occurred_at: string
  summary: string | null
}

/** The Kandidatenauswertung, written after a Qualifikationsgespräch. */
export interface AssessmentWriteDTO {
  fit_score?: number | null
  verdict?: string | null
  strengths?: string[]
  risks?: string[]
  client_summary?: string | null
  technologies?: string[]
  basis?: string | null
}

/** What a pasted Kandidatenauswertung was understood to say. Nothing is
 *  stored by parsing it: the form fills, the recruiter corrects and saves. */
export interface AuswertungParsedDTO {
  assessment: AssessmentWriteDTO
  profile: ProfileDTO
}

/** The Bewertungs-Prompt (ELI-41): assembled by code from the record, for
 *  the recruiter to paste into Claude. No model was asked. */
export interface EvaluationPromptDTO {
  prompt: string
  /** What went in, in the prompt's order: "Lebenslauf — cv.pdf", … */
  sources: string[]
  chars: number
}

/** Whether "Bewertung erstellen" can run, and with which model (ELI-42). */
export interface EvaluationProviderDTO {
  available: boolean
  model: string | null
}

/** An AI evaluation waiting for a recruiter — a proposal (ELI-42).
 *  `assessment` is what "Übernehmen" stores: the CHECKED fields. */
export interface EvaluationDTO {
  id: string
  status: string
  model: string | null
  provider: string | null
  generated_at: string | null
  text: string | null
  assessment: AssessmentWriteDTO | null
  flags: string[]
  client_text_withheld: boolean
  created_at: string
  expires_at: string
}

export interface ProcessJobDTO {
  job_id: string
  job_title: string
  company_id: string | null
  /** The mandate's own Ansprechpartner, not just someone at the client. */
  manager_id?: string | null
  company_name: string | null
  /** The Suchprofil — the other half of a mandate. */
  location: string | null
  must_have_skills: string[]
  salary_min: number | null
  salary_max: number | null
  salary_currency: string | null
  status: string | null
  candidates: ProcessCandidateDTO[]
}

/** What an uploaded file IS. Mirrors the backend's `DocumentKind`. */
export type DocumentKind = 'cv' | 'transkript' | 'zeugnis' | 'zertifikat' | 'coversheet' | 'sonstiges'

/** One file on a candidate — metadata only; the bytes come from its own URL. */
export interface CandidateDocumentDTO {
  id: string
  candidate_id: string
  kind: DocumentKind
  filename: string
  content_type: string
  byte_size: number
  created_at: string
}

/** Festanstellung, Freelance, or both — mirrors the backend's EmploymentForm. */
export type EmploymentForm = 'festanstellung' | 'freelance' | 'beides'

/** One company this tenant's candidates named as another active process.
 *  A business-development signal: whoever interviews the same profiles is a
 *  possible client. Sourced from what candidates said, not from a register. */
export interface CompetingEmployerDTO {
  company: string
  candidate_count: number
  candidates: string[]
}

/** Deterministic comparison of what a candidate needs with what a mandate
 *  pays. `negotiable` is a first-class answer, not a soft failure. */
export interface SalaryFitDTO {
  status: 'unknown' | 'fits' | 'negotiable' | 'above_band'
  detail: string | null
  minimum: number | null
  wish: number | null
}

/** PATCH body for a mandate's Suchprofil. Only what is sent is applied.
 *  `salary_max`, `location_radius_km` and `required_certifications` are hard
 *  filter inputs — editing them changes who the matcher excludes. */
export interface JobUpdatePayload {
  title?: string
  client_company_id?: string | null
  manager_id?: string | null
  location?: string | null
  location_radius_km?: number | null
  must_have_skills?: string[]
  required_certifications?: string[]
  requires_work_permit?: boolean
  salary_min?: number | null
  salary_max?: number | null
  salary_currency?: string
  status?: string
  tasks?: string | null
  nice_to_have_skills?: string[]
  start_date?: string | null
  team_size?: string | null
  interview_process?: string | null
  vacancy_reason?: string | null
}

/** POST body for a new mandate. The title is the only thing truly required —
 *  a search can start before the band, the region or the contact are known,
 *  and refusing it would mean nothing gets written down at all. */
export interface JobCreatePayload {
  title: string
  client_company_id?: string | null
  manager_id?: string | null
  location?: string | null
  must_have_skills?: string[]
  salary_min?: number | null
  salary_max?: number | null
  salary_currency?: string
  status?: string
}

/** One data source a workspace has connected — its own ATS, today aiFind.
 *  The stored password is never part of this: `has_secret` is all the UI
 *  gets, because a value the API does not emit cannot leak. */
export interface TenantSourceDTO {
  id: string
  kind: string
  label: string | null
  username: string
  status: string
  has_secret: boolean
  /** Which instance of the source this workspace is on — the keys the
   *  connector declares in `config_needs`. Not secret: a hostname is not a
   *  credential, and the screen has to show which instance is connected. */
  config: Record<string, string>
  /** What the next run will fetch — "full" walks every manager and candidate
   *  for their details and notes, "basic" takes the lists only (ELI-14). */
  import_scope: string
  import_requested_at: string | null
  last_run_at: string | null
  last_result: Record<string, number | string>
  last_error: string | null
}

export interface AtsSourceDTO {
  /** Connector key — written to every row it imports. */
  key: string
  label: string
  /** One line saying what it is. */
  hint: string
  /** "pull" — the product reads it on a schedule with stored credentials.
   *  "file" — a human uploads an export; nothing is fetched. */
  mode: 'pull' | 'file'
  /** Which credential fields the form must ask for; empty for a file. */
  needs: string[]
  /** Non-secret instance settings the form must ask for — which tenant of a
   *  multi-tenant system this workspace is on. Empty for a source that has
   *  one address for everybody, which is most of them. */
  config_needs: string[]
}

export interface SourceCapabilitiesDTO {
  kinds: string[]
  /** What each connector is called and needs, so the UI names no system
   *  itself — the server's registry is the list. */
  sources?: AtsSourceDTO[]
  /** False when the server has no ELIGO_SECRET_KEY — no credential can be
   *  stored at all, and the form says so instead of failing on submit. */
  secrets_configured: boolean
}

// ── Importing a file a customer exported from their old system ──

export interface ImportEntityDTO {
  key: string
  label: string
  hint: string
  fields: { name: string; label: string; required: boolean }[]
}

export interface ImportRowPlanDTO {
  line: number
  /** "create" | "update" | "skip" */
  action: string
  reason: string | null
  values: Record<string, unknown>
}

export interface ImportPreviewDTO {
  entity: string
  /** How the file was read — "CSV · Trennzeichen „;" · cp1252". */
  note: string
  columns: string[]
  /** Column → canonical field. A suggestion the recruiter can correct. */
  mapping: Record<string, string>
  row_count: number
  counts: Record<string, number>
  sample: ImportRowPlanDTO[]
  problems: string[]
}

export interface ImportResultDTO {
  created: number
  updated: number
  skipped: number
  problems: string[]
}

/** Who the server thinks you are. Courtesy for the UI — never the control:
 *  every admin-only endpoint checks the same token itself. */
export interface MeDTO {
  tenant_id: string
  user_id: string | null
  name: string
  /** "admin" | "recruiter" */
  role: string
  /** False when the Clerk token carried no role claim at all. */
  role_known: boolean
}

/** A gated feature as `GET /features` reports it (backend `domain/features`). */
export interface FeatureStatusDTO {
  key: string
  /** German, from the server; rendered through `t()`. */
  label: string
  /** The operator released it for this workspace. */
  available: boolean
  /** Available AND an admin accepted the current terms. */
  enabled: boolean
  reason: string | null
  terms_version: string
  /** The binding German text the admin accepts. */
  terms: string
  accepted_by: string | null
  accepted_at: string | null
  /** For a feature reached from outside Eligo: the exact address to connect to. */
  connect_url: string | null
}

/** A change an AI client proposed (backend `domain/proposals`). Applied only
 *  when somebody in the workspace confirms it here. */
export interface ProposalDTO {
  id: string
  /** "step" | "candidate_note" */
  kind: string
  /** pending · confirmed · declined · stale · expired */
  status: string
  title: string
  tool: string
  /** The state the AI client saw. */
  before: Record<string, unknown>
  /** What confirming applies. */
  after: Record<string, unknown>
  reason: string | null
  asked_by_name: string | null
  client_id: string | null
  created_at: string
  expires_at: string
  decided_by_name: string | null
  decided_at: string | null
}

/** One line of a record's change history, from the receipt ledger. */
export interface HistoryEntryDTO {
  at: string
  actor: string
  agent: string
  field: string | null
  summary: string
  /** What the field became; null once its provenance record was erased, ""
   *  for a cleared field. Absent from a backend older than 2026-11-02. */
  value?: string | null
  source: string | null
}

/** One Art. 14 notice / opt-in request sent to one candidate.
 *
 *  `body` is the text as it was sent, with the opt-in token redacted to `…`:
 *  those links are the candidate's credential, and a recruiter holding them
 *  could answer on their behalf. */
export interface CandidateNoticeDTO {
  id: string
  candidate_id: string
  email: string
  /** pending · sent · failed · opted_in · opted_out */
  status: string
  subject: string
  body: string
  provider: string | null
  sent_at: string | null
  responded_at: string | null
  failure_reason: string | null
  requested_by: string | null
  created_at: string
}

/** Whether this deployment can send email at all. */
export interface NoticeCapabilityDTO {
  configured: boolean
  provider: string
  sender: string | null
}

/** One value read out of a job advert, and how plainly the advert said it. */
export interface ProposedValueDTO {
  value: string
  confidence: number
}

/** What a job advert appears to say (ELI-6). **Not** a mandate — reading an
 *  advert creates nothing. `must_have_skills` are hard filters that exclude
 *  candidates, so they arrive as suggestions a human ticks. */
export interface JobSpecProposalDTO {
  title: ProposedValueDTO | null
  location: ProposedValueDTO | null
  salary_min: ProposedValueDTO | null
  salary_max: ProposedValueDTO | null
  employment_form: ProposedValueDTO | null
  must_have_skills: ProposedValueDTO[]
  /** The advert's own words, so a proposal can be checked without reopening
   *  the link. */
  excerpt: string
  source_url: string | null
}


// ── Agency finder (Eligo's own leads; allowlisted workspaces only) ──

/** One signal behind a verdict or a score, with the evidence for it. */
export interface AgencyReasonDTO {
  code: string
  points: number | null
  evidence: Record<string, unknown>
}

export type AgencyVerdict = 'agency' | 'unclear' | 'client'

export interface AgencyProfileDTO {
  id: string
  group_key: string
  name: string
  primary_company_id: string
  verdict: AgencyVerdict
  score: number
  open_postings: number
  new_28d: number
  branches: number
  region: string | null
  city: string | null
  /** berufsfeld → open ads */
  fields: Record<string, number>
  reasons: AgencyReasonDTO[]
  /** UNVERIFIED — the agency's likely website, from its own ads, best first. */
  website_candidates: WebsiteCandidateDTO[]
  refreshed_at: string
}

export interface WebsiteCandidateDTO {
  domain: string
  /** Ads that name this domain. */
  ads: number
  /** The domain carries a distinctive word of the firm's name. */
  name_match: boolean
  /** Named like a known employer — probably the agency's client. */
  likely_client: boolean
  posting_ids: string[]
  /** Outcome of the Impressum check, once made. */
  check?: 'verified' | 'not_named' | 'no_impressum' | 'blocked' | 'error' | string | null
}

export interface AgencyPageDTO {
  items: AgencyProfileDTO[]
  limit: number
  offset: number
}

export interface AgencyDetailDTO {
  profile: AgencyProfileDTO
  branches: HubCompanyDTO[]
  postings: HubJobPostingDTO[]
  contacts: CompanyContactsDTO
}

/** ELI-23 "Kontakte": a contact taken from Markt, not yet a vetted manager. */
export interface ContactRowDTO {
  manager_id: string
  /** ELI-69: "Angelegt von" — the account that added it, as named then; null = unknown. */
  created_by_user_id?: string | null
  created_by_name?: string | null
  company_id: string
  company_name: string
  full_name: string
  role_title: string | null
  phone: string | null
  /** ELI-76: every number, the primary (= `phone`) first. */
  phones?: ManagerPhoneDTO[]
  email: string | null
  linkedin_url: string | null
  xing_url: string | null
  added_at: string | null
  source: string
  source_detail: string | null
  /** ELI-65: entered by hand ("+ Lead"), not taken from Markt. */
  manual?: boolean
  art14_outstanding: boolean
  /** ELI-32: marked "Nicht mehr kontaktieren" — shown, never due. */
  do_not_contact_at?: string | null
  /** ELI-60: "Kein Interesse" since — only under that filter. */
  no_interest_at?: string | null
  /** ELI-66: removed by hand — why; null with a date = "Kein Interesse" from a call. */
  removed_reason?: RemoveReason | null
  last_outcome: string | null
  last_call_at: string | null
  last_call_by: string | null
  next_action_at: string | null
  due: boolean
  /** ELI-37: the jobs connected to the person, newest ad first (at most 5). */
  jobs?: LeadJobDTO[]
  /** ELI-62: rows of the contact history, and when the latest happened. */
  note_count?: number
  last_note_at?: string | null
  /** A history row or a free-text note — "Mit Notizen". */
  has_notes?: boolean
  /** ELI-81: the five checklist boxes, derived from the notes. */
  checklist?: ChecklistStepDTO[]
}

/** ELI-81: one box of the lead checklist — `at`/`by` name the earliest
 *  note or Wiedervorlage behind it. */
export interface ChecklistStepDTO {
  key: string
  done: boolean
  at: string | null
  by: string | null
}

export interface ManagerChecklistDTO {
  manager_id: string
  steps: ChecklistStepDTO[]
}

/** ELI-65: "+ Lead" — a lead entered by hand. The company is named; an
 *  existing workspace company of that name is used, else one is created. */
export interface LeadCreateBody {
  job_title: string
  source_url?: string | null
  full_name: string
  role_title?: string | null
  company_name: string
  /** ELI-78: from a company page — the lead goes to that company. */
  company_id?: string
  /** ELI-77: the person's LinkedIn/XING profile, in one spelling — never fetched. */
  profile_url?: string | null
  /** ELI-73: the fields came from ad text the recruiter pasted (no link). */
  from_pasted_text?: boolean
  email?: string | null
  phone?: string | null
  /** Erased here on request and come back of their own accord (409 otherwise). */
  override_suppression?: boolean
}

/** ELI-73: one person a job ad names — a proposal for the "+ Lead" form. */
export interface LeadPrefillContactDTO {
  full_name: string
  role_title: string | null
  email: string | null
  phone: string | null
  /** "rules" (deterministic) or "model" (nightly pass, checked word for word). */
  found_by: 'rules' | 'model'
  quote: string | null
}

/** ELI-73: `POST /managers/leads/prefill` — read from Markt or pasted text, nothing saved. */
export interface LeadPrefillDTO {
  found: 'corpus' | 'not_in_corpus' | 'text'
  job_title: string | null
  company_name: string | null
  posting_id: string | null
  source_url: string | null
  is_agency: boolean
  contacts: LeadPrefillContactDTO[]
  /** The workspace's erasures cannot be checked right now: nobody proposed. */
  contacts_withheld?: boolean
}

/** ELI-37: an ad naming the lead (`url`) and/or this workspace's job (`job_id`). */
export interface LeadJobDTO {
  title: string
  location: string | null
  url: string | null
  posting_id: string | null
  job_id: string | null
}

export interface CompanyFacetDTO {
  company_id: string
  name: string
  contacts: number
  /** ELI-30: the company's switchboard from its own Impressum, if verified. */
  switchboard?: SwitchboardDTO | null
}

/** ELI-43: Lead / Kunde as a person set it. */
export type CompanyStatus = 'client' | 'lead'

/** ELI-43: "+ Unternehmen" — `POST /companies`. */
export interface NewCompanyPayload {
  name: string
  location: string | null
  website: string | null
  status: CompanyStatus
  is_client: boolean
}

/** ELI-33: one row of Unternehmen — every company of the workspace. */
export interface CompanyOverviewRowDTO {
  id: string
  name: string
  location: string | null
  managers: number
  leads: number
  mandates: number
  /** ELI-31: taken from Markt ("Übernehmen"), no contact and no manager yet. */
  markt_lead?: boolean
  /** ELI-43: a person's Lead / Kunde, if one was set — then it decides. */
  status?: CompanyStatus | null
  last_contact_at: string | null
  /** ELI-33 2b: Markt sites of the same name waiting for a yes or no. */
  to_review?: number
  /** ELI-69: "Angelegt von" — the account that added it, as named then; null = unknown. */
  created_by_user_id?: string | null
  created_by_name?: string | null
}

/** ELI-69: one choice of the "Angelegt von" filter. */
export interface CreatorDTO {
  user_id: string
  name: string
}

export interface CompanyPersonDTO {
  id: string
  full_name: string
  role_title: string | null
  email: string | null
  phone: string | null
  stage: string
  last_contact_at: string | null
  /** ELI-60: a lead with "Kein Interesse" since then. */
  no_interest_at?: string | null
  /** ELI-66: removed by hand — why; null with a date = "Kein Interesse" from a call. */
  removed_reason?: RemoveReason | null
  /** ELI-78: a manager "Zu Leads" would accept — added by hand, no contact, no mandate. */
  can_be_lead?: boolean
}

/** ELI-33: one company — its managers, leads, mandates, Impressum switchboard. */
export interface CompanyPageDTO {
  company: {
    id: string
    name: string
    location: string | null
    domain: string | null
    industry: string | null
    source: string | null
    /** ELI-43: Kunde / Lead — set by a person, else from the counts; null: neither. */
    status?: CompanyStatus | null
    /** True when `status` is a person's decision, not derived from the counts. */
    status_set?: boolean
    /** ELI-64: "Rahmenvertrag abgeschlossen am" (YYYY-MM-DD), set by a person. */
    framework_contract_on?: string | null
    framework_contract_by_name?: string | null
    /** ELI-69: "Angelegt von" — the account that added it, as named then; null = unknown. */
    created_by_user_id?: string | null
    created_by_name?: string | null
    /** ELI-79: Markt's "Personalberatung" (a linked site's name) and this
     *  workspace's correction — null follows Markt. */
    agency?: CompanyAgencyDTO | null
  }
  managers: CompanyPersonDTO[]
  leads: CompanyPersonDTO[]
  mandates: { id: string; title: string; status: string; location: string | null }[]
  switchboard: SwitchboardDTO | null
  /** ELI-33: open jobs in Markt and the careers page. */
  market: CompanyMarketDTO
  /** ELI-33 2b: same name in Markt, another or unknown town — to confirm. */
  suggestions?: MarketSuggestionDTO[]
}

export interface CompanyAgencyDTO {
  markt: boolean
  override: boolean | null
}

/** ELI-79: what "Mit anderem Unternehmen zusammenführen" would move. */
export interface CompanyMergePreviewDTO {
  source: { id: string; name: string; location: string | null }
  target: { id: string; name: string; location: string | null }
  managers: number
  leads: number
  mandates: number
  market_links: number
  notes: number
  follow_ups: number
  /** Fields the kept company is missing and takes from the duplicate. */
  fills: string[]
  status_carried: boolean
  /** People at both under the same name — not merged automatically. */
  same_names: string[]
}

export interface MarketSuggestionDTO {
  hub_company_id: string
  name: string
  city: string | null
  postal_code: string | null
  open_ads: number
  sample_titles: string[]
}

/** ELI-33: what a company is hiring for now, from Markt. */
export interface CompanyMarketDTO {
  linked: boolean
  total: number
  jobs: { title: string; city: string | null; posted_at: string | null; source: string; url: string | null }[]
  careers: { url: string; kind: 'careers' | 'website' | string } | null
}

/** ELI-30: as the employer's own Impressum publishes it. */
export interface SwitchboardDTO {
  phone: string | null
  vat_id: string | null
  register: string | null
  register_court: string | null
  impressum_url: string | null
  domain: string
  checked_at: string
}

/** ELI-62: leads per notes chip, under the other filters. */
export interface NoteCountsDTO {
  all: number
  none: number
  with: number
}

export interface ContactPageDTO {
  rows: ContactRowDTO[]
  total: number
  truncated: boolean
  note_counts?: NoteCountsDTO
  companies: CompanyFacetDTO[]
  /** ELI-60: leads hidden as "Kein Interesse" — the filter chip's count. */
  no_interest_total?: number
}

/** ELI-44: a Wiedervorlage — a dated to-do on a lead, a manager or a candidate. */
export interface FollowUpDTO {
  id: string
  manager_id: string | null
  candidate_id: string | null
  source_interaction_id: string | null
  /** The recruiter's calendar day, `YYYY-MM-DD`. */
  due_date: string
  /** Wall-clock time, `HH:MM:SS`, when one was given. */
  due_time: string | null
  text: string
  status: 'open' | 'done'
  /** 'process' (ELI-82): made when a candidate was presented — the client's
   *  feedback, due two working days later. */
  origin: 'manual' | 'note' | 'process'
  /** The process it belongs to, for origin 'process'. */
  application_id?: string | null
  created_at: string
  created_by_name: string | null
  done_at: string | null
  done_by_name: string | null
  subject_kind: 'lead' | 'manager' | 'candidate'
  person_name: string
  company_id: string | null
  company_name: string | null
}

/** ELI-44: a follow-up date read out of a note — offered, never created. */
export interface FollowUpSuggestionDTO {
  due_date: string
  phrase: string
}

export interface FollowUpWrite {
  manager_id?: string | null
  candidate_id?: string | null
  due_date: string
  due_time?: string | null
  text: string
  source_interaction_id?: string | null
  origin?: 'manual' | 'note'
}

/** Who a follow-up is about — exactly one of the two. */
export type FollowUpSubject = { managerId: string } | { candidateId: string }

/** The workspace's CI for the cover sheet (ELI-20). Admin-edited in
 *  Einstellungen; the logo is served from its own URL. */
export interface BrandingDTO {
  company_name: string | null
  company_line: string | null
  legal_text: string | null
  primary_color: string
  contact_phone: string | null
  has_logo: boolean
  /** ELI-55: the workspace's icon in the cockpit header. */
  has_header_icon: boolean
  updated_at: string | null
  updated_by_name: string | null
}

export interface BrandingWrite {
  company_name: string | null
  company_line: string | null
  legal_text: string | null
  primary_color: string
  contact_phone: string | null
}

/** Mirrors the backend's `CoverSheetVariant`. */
export type CoverSheetVariant = 'cover' | 'cover_cv' | 'cover_cv_references' | 'anonymous'

export interface CoverSheetAttachmentDTO {
  document_id: string
  filename: string
  kind: DocumentKind
  included: boolean
  reason: 'not_pdf' | 'unreadable' | 'encrypted' | null
}

/** What the PDF will hold, before anyone downloads it. `missing` holds the
 *  German section labels as printed on the page; the UI translates them. */
export interface CoverSheetPreviewDTO {
  variant: CoverSheetVariant
  title: string
  position: string | null
  position_source: 'mandate' | 'given' | 'current_title' | null
  missing: string[]
  attachments: CoverSheetAttachmentDTO[]
  branding_missing: ('logo' | 'company_line' | 'legal_text')[]
}

export interface CoverSheetParams {
  variant: CoverSheetVariant
  application_id?: string
  position?: string
  contact_name?: string
  contact_email?: string
  contact_phone?: string
}

// ── Tracking (ELI-15, ELI-64) ──

export type TrackingPeriod = 'woche' | 'monat' | 'quartal'

export interface KpiDTO {
  key: string
  /** German label; the dictionary is keyed by it. */
  label: string
  source: string
  /** 'business' · 'bd' · 'prozess' — the ticket's three headings. */
  group: string
  unit: 'count' | 'eur'
  /** null when nothing measures this KPI — render the reason, not a 0. */
  ist: number | null
  /** null when no target is set. Distinct from 0, which is a target of none. */
  ziel: number | null
  /** Umsatz only: closed deals with no Honorar entered. */
  missing: number
  available: boolean
  unavailable_because: string
}

/** A goal belonging to people: one consultant's, or one shared by several. */
export interface GoalDTO {
  id: string
  kpi: string
  label: string | null
  members: string[]
  shared: boolean
  /** null before `valid_from` — no goal yet, not a goal of 0. */
  ziel: number | null
  valid_from: string | null
  ist: number
}

/** One transition of the Prozess funnel. */
export interface FunnelStepDTO {
  from_key: string
  to_key: string
  from_label: string
  to_label: string
  of: number
  reached: number
  /** null when `of` is 0. */
  ratio: number | null
  /** null when no pair of dates could be measured. */
  median_days: number | null
  source: string
}

export interface TrackingDTO {
  period: TrackingPeriod
  period_start: string
  period_end: string
  /** null = the whole workspace. */
  actor_user_id: string | null
  kpis: KpiDTO[]
  goals: GoalDTO[]
  funnel: FunnelStepDTO[]
}

/** ELI-74 Team-Übersicht: one person's figure on one KPI. */
export interface TeamCellDTO {
  key: string
  /** null when nothing measures this KPI. */
  ist: number | null
  /** Umsatz only: closed deals with no Honorar entered. */
  missing: number
  /** null when no goal applies — no percentage, never 0 %. */
  ziel: number | null
  /** 'own' · 'team' (Team-Standard) · 'shared' (a group's goal) · null. */
  ziel_from: 'own' | 'team' | 'shared' | null
}

export interface TeamRowDTO {
  /** 'person' · 'unassigned' (rows nobody is recorded for) · 'group'. */
  kind: 'person' | 'unassigned' | 'group'
  actor_user_id: string | null
  members: string[]
  /** The recorded name or the id; the UI names members from Clerk. */
  name: string
  cells: TeamCellDTO[]
}

export interface TeamDTO {
  period: TrackingPeriod
  period_start: string
  period_end: string
  kpis: Pick<KpiDTO, 'key' | 'label' | 'source' | 'group' | 'unit' | 'available'>[]
  rows: TeamRowDTO[]
}

/** Somebody with activity in the record, for the per-consultant switch. */
export interface ConsultantDTO {
  actor_user_id: string | null
  name: string
  events: number
}

export interface TargetDTO {
  id: string
  actor_user_id: string | null
  kpi: string
  period: TrackingPeriod
  value: number
  members: string[]
  label: string | null
  valid_from: string | null
}

export interface TargetWritePayload {
  kpi: string
  period: TrackingPeriod
  value: number
  actor_user_id?: string | null
  members?: string[]
  label?: string | null
  valid_from?: string | null
}

export interface TrackingTilesDTO {
  tiles: string[]
  saved: boolean
}
