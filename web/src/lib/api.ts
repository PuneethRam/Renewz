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
