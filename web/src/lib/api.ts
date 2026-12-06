// Thin client for the FastAPI backend. The browser never sees LLM keys or other secrets.

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const SESSION_KEY = "renewz_session";

export const DIMENSIONS = [
  "problem_solving",
  "product_intelligence",
  "ai_leverage",
  "technical_judgment",
  "execution",
  "communication",
] as const;
export type Dimension = (typeof DIMENSIONS)[number];

// Startup readiness (framework 2.0.0): scored observed behaviours, never weighted, shown first.
export const READINESS_DIMENSIONS = ["ownership", "learning"] as const;
export type ReadinessDimension = (typeof READINESS_DIMENSIONS)[number];
export const SCORED_DIMENSIONS = [...READINESS_DIMENSIONS, ...DIMENSIONS] as const;
export type ScoredDimension = ReadinessDimension | Dimension;

export const DIMENSION_LABELS: Record<ScoredDimension, string> = {
  ownership: "Ownership",
  learning: "Learning",
  problem_solving: "Problem solving",
  product_intelligence: "Product intelligence",
  ai_leverage: "AI leverage",
  technical_judgment: "Technical judgment",
  execution: "Execution",
  communication: "Communication",
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: unknown,
  ) {
    super(Array.isArray(detail) ? detail.map(errorText).join("; ") : errorText(detail));
  }
}

function errorText(d: unknown): string {
  if (typeof d === "string") return d;
  if (d && typeof d === "object" && "msg" in d) {
    const e = d as { msg: string; loc?: unknown[] };
    return e.loc ? `${e.loc.slice(1).join(".")}: ${e.msg}` : e.msg;
  }
  return JSON.stringify(d);
}

export const session = {
  get: () => (typeof window === "undefined" ? null : window.localStorage.getItem(SESSION_KEY)),
  set: (token: string) => window.localStorage.setItem(SESSION_KEY, token),
  clear: () => window.localStorage.removeItem(SESSION_KEY),
};

export async function api<T>(
  path: string,
  opts: { method?: string; body?: unknown; auth?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  const token = opts.auth === false ? null : session.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${API_URL}${path}`, {
    method: opts.method ?? "GET",
    headers,
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data?.detail ?? res.statusText);
  return data as T;
}

/** Download an authenticated file (the API needs the bearer token, so a plain link won't do). */
export async function download(path: string, filename: string): Promise<void> {
  const token = session.get();
  const res = await fetch(`${API_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new ApiError(res.status, data?.detail ?? res.statusText);
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// ---- response shapes (mirrors the FastAPI responses; generated types come with the OpenAPI step)

export type Weights = Record<Dimension, number>;
export type Responsibility = { responsibility: string; dimensions: Dimension[] };

export type RoleConfig = {
  id: string;
  version: number;
  status: "draft" | "locked";
  locked_at: string | null;
  framework_version: string;
  weights: Weights;
  subfocus: Partial<Record<Dimension, string[]>>;
  responsibility_map: Responsibility[];
  assignment: null | {
    code: string;
    version: string;
    rubric_version: string;
    title: string;
    followup_ordinals: number[];
    rationale: string | null;
  };
  draft_source: null | { provider: string; model: string; prompt: string };
};

export type Role = {
  id: string;
  org_id: string;
  title: string;
  role_key: "ai_product_engineer" | "full_stack_engineer";
  jd_text: string;
  created_at: string;
  config?: RoleConfig | null;
};

export type Me = {
  id: string;
  email: string;
  name: string;
  orgs: { id: string; name: string; role: "employer_admin" | "employer_viewer" | "reviewer" }[];
};

export type AssignmentOption = {
  code: string;
  version: string;
  rubric_version: string;
  title: string;
  time_box_minutes: number;
  primary_signals: Dimension[];
  recommended: boolean;
  rationale: string;
  brief_md: string;
  rubric: Record<Dimension, { L2: string; L3: string; L5: string }>;
  followups: { ordinal: number; text: string }[];
  followups_to_ask: number;
};

export type InvitationRow = {
  id: string;
  candidate_name: string;
  candidate_email: string;
  status: string;
  invited_at: string;
  expires_at: string;
  config_version: number;
  assignment: string;
  evaluation: EvaluationSummary | null;
};

export type EvaluationSummary = {
  id: string;
  status: "queued" | "extracting" | "scoring" | "proposed" | "in_review" | "approved" | "released" | "failed";
  status_detail: string | null;
};

export type PortalView = {
  status: "invited" | "started" | "submitted" | "withdrawn" | "expired";
  expires_at: string;
  employer: string;
  role_title: string;
  assignment: { code: string; version: string; title: string; time_box_minutes: number; brief_md: string };
  followups: { id: string; text: string }[];
  notice: { version: string; body_md: string };
  consents: Partial<Record<"assessment" | "retention", boolean>>;
  submitted_at: string | null;
  report_released: boolean;
  feedback: CandidateFeedback | null;
};

// ---- startup readiness: the feedback round (Part 2)

export type CommentKind = "gap" | "pushback" | "stretch";
export const COMMENT_KINDS: CommentKind[] = ["gap", "pushback", "stretch"];

export type LearningNote = { changed: string; learned: string; differently: string };

export type CandidateFeedback = {
  status: "open" | "closed" | "replied";
  sent_at: string;
  due_at: string;
  comments: { id: string; ordinal: number; kind: CommentKind; label: string; body_md: string; reply_md: string | null }[];
  learning_note: LearningNote | null;
};

export type FeedbackComment = {
  id: string;
  kind: CommentKind;
  label: string;
  body_md: string;
  ai_draft_md: string | null;
  expected_note: string;
  cited_refs: string[];
  reply_md: string | null;
};

export type ReviewerFeedback = {
  status: "not_started" | "drafted" | "sent" | "no_reply" | "replied" | "processing" | "processed" | "failed";
  available: boolean;
  templates: Record<CommentKind, string>;
  id?: string;
  status_detail?: string | null;
  ownership_locked?: { status: ScoreStatus; level: number | null; confidence: Confidence; evidence: string[]; locked_at: string };
  draft_llm_call_id?: string | null;
  sent_at?: string | null;
  due_at?: string | null;
  replied?: boolean;
  learning_note?: LearningNote | null;
  part1_commit_sha?: string;
  part2_commit_sha?: string | null;
  history_rewritten?: boolean | null;
  comments?: FeedbackComment[];
};

// ---- startup readiness step 4: the candidate's own feedback copy and the 30/60/90-day check-in

export type FeedbackCopyItem = { did_well: string; work_on: string };
export type FeedbackCopyItems = Record<ReadinessDimension, FeedbackCopyItem>;

export type ReviewerFeedbackCopy = {
  items: FeedbackCopyItems | null;
  updated_at: string | null;
  editable: boolean;
  required_for_release: boolean;
};

export type FeedbackCopy = {
  note: string;
  readiness: {
    dimension: ReadinessDimension;
    name: string;
    status: ScoreStatus;
    level: number | null;
    level_label: string | null;
    did_well: string | null;
    work_on: string | null;
    next_level: { level: number; label: string; looks_like: string } | null;
  }[];
  feedback_round: {
    comments: { ordinal: number; label: string; body_md: string; reply_md: string | null }[];
    learning_note: LearningNote | null;
  } | null;
};

export type CheckinRating = { level: number | null; example: string };
export type Checkin = {
  recorded_at: string;
  still_in_role: boolean;
  ownership: CheckinRating;
  learning: CheckinRating;
};
export type CheckinForm = {
  id: string;
  version: string;
  title: string;
  purpose: string;
  instructions: string[];
  never_ask: string[];
  example_min_chars: number;
  questions: { key: ReadinessDimension; name: string; question: string; anchors: Record<string, string> }[];
};
export type Outcome = {
  form: CheckinForm;
  can_mark_hired: boolean;
  hire: { started_on: string; recorded_at: string } | null;
  checkpoints: {
    day: number;
    due_on: string;
    opens_on: string;
    status: "upcoming" | "open" | "recorded" | "closed";
    overdue: boolean;
    checkin: Checkin | null;
  }[];
  assessed: Partial<Record<ReadinessDimension, number | null>>;
};

// ---- week 5: review, reports, compare

export type Confidence = "low" | "medium" | "high";
export type ScoreStatus = "scored" | "insufficient_evidence";
export type Segment = "explain" | "change" | "debug" | "defend";
export const SEGMENTS: Segment[] = ["explain", "change", "debug", "defend"];

export type EvidenceItem = {
  id: string;
  ref: string;
  source: string;
  pointer: string;
  excerpt: string;
  features: Record<string, unknown>;
};

export type DimensionReview = {
  dimension: ScoredDimension;
  group?: "readiness" | "technical";
  proposed_status: ScoreStatus;
  proposed_level: number | null;
  proposed_confidence: Confidence;
  proposed_rationale: string;
  limitations: string;
  evidence: { ref: string; evidence_item_id: string; note: string; origin: "llm" | "reviewer" }[];
  decision: "pending" | "approved" | "overridden";
  final_level: number | null;
  final_status: ScoreStatus | null;
  final_confidence: Confidence | null;
};

export type Override = {
  dimension: ScoredDimension;
  field: string;
  from: string | null;
  to: string | null;
  reason: string;
  at: string;
};

export type LiveNote = {
  id: string;
  evidence_ref: string | null;
  segment: Segment;
  question: string;
  answer_summary: string;
  evidence_pointer: string | null;
  hints: string | null;
  dimension_tags: ScoredDimension[];
  observed_level: number | null;
};

// ---- startup readiness M3: the live session

export type LockedProposal = { status: ScoreStatus; level: number | null; confidence: Confidence; evidence: string[]; locked_at: string };
export type LiveStepCode = "LS1" | "LS2" | "LS3" | "LS4";
export type LiveStep = {
  code: LiveStepCode;
  segment: Segment;
  title: string;
  minutes: string;
  feeds: ("ownership" | "learning")[];
  read_out: string[];
  note_down: string;
  signs: Partial<Record<"weak" | "typical" | "strong", string>>;
  paste_into_chat: string;
  technical_problem: string;
  probes: string;
};
export type LiveScript = {
  kit: string;
  script_version: string;
  duration_minutes: number;
  interviewer_rules: string[];
  never_ask: string;
  dont_write_down: string;
  opening: string;
  steps: LiveStep[];
  next_month_file: { name: string; media_type: string; sha256: string };
  next_month_key: string;
};
export type LiveLevel = {
  status: ScoreStatus;
  level: number | null;
  confidence: Confidence;
  evidence: { ref: string; note: string }[];
  rationale: string;
  limitations: string;
  llm_call_id: string | null;
};
export type LockedLiveLevel = {
  status: ScoreStatus;
  level: number | null;
  confidence: Confidence;
  evidence: string[];
  changed_from_draft: boolean;
  reason: string | null;
};
export type YesPartlyNo = "yes" | "partly" | "no";
export type LiveNotes = {
  step1: { user_named: string; top_asks: string; northwind_mentioned: "yes" | "no" | null };
  step2: { shown: string; where_looked: string; found_in_code: YesPartlyNo; unverified_claims: string };
  step3: {
    ran_on_new_file: "yes" | "no" | "technical_problem";
    what_broke: string;
    other_noticed: string;
    enterprise_decision: string;
    checked_after: YesPartlyNo | null;
    ai_use: string;
    tell_head_of_product: string;
  };
  step4: { differently: string; bq_example: string };
  timing: string;
  technical_problem: string;
};
export type ReviewerLiveSession = {
  status: "not_started" | "prepared" | "notes_recorded" | "locked";
  available: boolean;
  blocker: string | null;
  ownership_locked: LockedProposal | null;
  row_choices: Record<string, string> | null;
  id?: string;
  kit?: string;
  kit_sha256?: string;
  learning_locked?: LockedProposal;
  step2?: {
    row: number;
    rule: 1 | 2 | 3;
    rule_text: string;
    sentence: string;
    reason: string;
    source: "ai" | "fallback" | "reviewer";
    llm_call_id: string | null;
    excluded_rows: number[];
  };
  script?: LiveScript;
  notes?: (LiveNotes & { evidence_refs: Record<LiveStepCode, string> }) | null;
  notes_recorded_at?: string | null;
  l_draft?: Record<"ownership" | "learning", LiveLevel> | null;
  l_locked?: Record<"ownership" | "learning", LockedLiveLevel> | null;
  locked_at?: string | null;
};

export type Workbench = {
  id: string;
  status: EvaluationSummary["status"];
  status_detail: string | null;
  versions: Record<string, string | number>;
  flags: { kind: string; detail: string }[];
  provisional_index: string | null;
  index_note: string;
  dimensions: DimensionReview[];
  llm_calls: { id: string; provider: string; model: string; prompt: string; status: string }[];
  evidence_items: EvidenceItem[];
  live_notes: LiveNote[];
  feedback: ReviewerFeedback;
  live_session: ReviewerLiveSession;
  candidate_feedback: ReviewerFeedbackCopy | null;
  overrides: Override[];
  verification_guide: Record<Segment, string>;
  identity: null | { name: string; email: string; repo_url: string };
};

export type QueueRow = {
  evaluation_id: string;
  status: string;
  role_id: string;
  role_title: string;
  assignment: string;
  submitted_at: string;
  flags: string[];
  decided_dimensions: number;
};

export type ReportDimension = {
  dimension: ScoredDimension;
  name: string;
  weight?: number; // technical dimensions only
  status: ScoreStatus;
  level: number | null;
  level_label: string | null;
  confidence: Confidence;
  decision: "approved" | "overridden";
  rationale: string;
  limitations: string;
  review_reasons: string[];
  evidence: { ref: string; source: string; pointer: string; excerpt: string; note: string; added_by: string }[];
};

export type Report = {
  evaluation_id: string;
  status: "approved" | "released";
  released_at: string | null;
  approved_at: string | null;
  role: { id: string; title: string; role_key: string };
  assignment: { code: string; version: string; title: string };
  versions: { framework: string; role_config: number; assignment: string; rubric: string; pipeline: string; models: string[] };
  index: string | null;
  index_note: string;
  index_renormalised: boolean;
  incomplete_evidence: boolean;
  readiness?: ReportDimension[];
  readiness_note?: string | null;
  profile: ReportDimension[];
  strengths: string[];
  development_areas: string[];
  verify_live: { dimension: ScoredDimension; name: string; why: string }[];
  limitations: string[];
  // candidate view only
  feedback_copy?: FeedbackCopy | null;
  // employer view only
  candidate?: { name: string; email: string; repo_url: string } | null;
  overrides?: Override[];
  flags?: { kind: string; detail: string }[];
  verification_guide?: Record<Segment, string>;
  live_notes?: LiveNote[];
};

export type CompareResult = {
  role_id: string;
  dimensions: ScoredDimension[];
  index_note: string;
  columns: {
    evaluation_id: string;
    candidate: { name: string } | null;
    role_config: number;
    weights: Weights;
    index: string | null;
    incomplete_evidence: boolean;
    flags: string[];
    dimensions: Partial<Record<ScoredDimension, { status: ScoreStatus; level: number | null; confidence: Confidence }>>;
  }[];
};
