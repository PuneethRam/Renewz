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

export const DIMENSION_LABELS: Record<Dimension, string> = {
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
};
