"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import {
  api,
  download,
  type Confidence,
  DIMENSION_LABELS,
  SCORED_DIMENSIONS,
  type ScoredDimension,
  type DimensionReview,
  type EvidenceItem,
  type CommentKind,
  type ReviewerFeedback,
  type ScoreStatus,
  type Segment,
  SEGMENTS,
  type Workbench,
} from "@/lib/api";
import { LevelBar } from "@/lib/report";
import { ErrorBox, useMe } from "@/lib/ui";
import { CandidateFeedbackPanel } from "./candidate-feedback";
import { LiveSessionPanel } from "./live-session";

const REVIEWABLE = ["proposed", "in_review"];

export default function ReviewWorkbench({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { me } = useMe();
  const [wb, setWb] = useState<Workbench | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [source, setSource] = useState("all");
  const [focus, setFocus] = useState<string | null>(null);

  const load = useCallback(() => {
    api<Workbench>(`/review/${id}`).then(setWb).catch(setError);
  }, [id]);
  useEffect(load, [load]);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      const out = await fn();
      if (out && typeof out === "object" && "dimensions" in out) setWb(out as Workbench);
      else load();
    } catch (e) {
      setError(e);
    }
  }

  if (error && !wb) return <ErrorBox error={error} />;
  if (!wb) return <p className="muted">Loading…</p>;
  const open = REVIEWABLE.includes(wb.status);
  const pending = wb.dimensions.filter((d) => d.decision === "pending").length;
  const isAdmin = !!me?.orgs.some((o) => o.role === "employer_admin");
  const sources = Array.from(new Set(wb.evidence_items.map((e) => e.source)));
  const shown = wb.evidence_items.filter((e) => source === "all" || e.source === source);

  return (
    <>
      <div className="row spread">
        <div>
          <h1>Review · {wb.identity ? wb.identity.name : "anonymous submission"}</h1>
          <p className="muted">
            {wb.versions.assignment} · rubric {wb.versions.rubric} · framework {wb.versions.framework} · role config v
            {wb.versions.role_config} <span className="badge">{wb.status}</span>
          </p>
        </div>
        <div className="row">
          <Link href="/review">← Queue</Link>
          {(wb.status === "approved" || wb.status === "released") && <Link href={`/reports/${wb.id}`}>Report →</Link>}
        </div>
      </div>
      <ErrorBox error={error} />

      {wb.identity && (
        <div className="panel">
          Scoring is locked. Candidate: <strong>{wb.identity.name}</strong> ({wb.identity.email}) ·{" "}
          <a href={wb.identity.repo_url} rel="noreferrer noopener" target="_blank">
            {wb.identity.repo_url}
          </a>
          {wb.status === "approved" && isAdmin && (
            <button
              className="primary"
              style={{ marginLeft: 12 }}
              disabled={!!wb.candidate_feedback && !wb.candidate_feedback.items}
              title={wb.candidate_feedback && !wb.candidate_feedback.items ? "Write the feedback for the candidate first" : undefined}
              onClick={() => act(() => api(`/evaluations/${wb.id}/release`, { method: "POST" }))}>
              Release report
            </button>
          )}
        </div>
      )}

      {wb.flags.length > 0 && (
        <div className="panel">
          <h3>Flags</h3>
          <p className="muted">Flags inform your judgment. They never lower a score by themselves.</p>
          <ul>
            {wb.flags.map((f, i) => (
              <li key={i}>
                <span className="badge">{f.kind}</span> {f.detail}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="workbench">
        <section>
          <h2>Dimensions</h2>
          {wb.dimensions.map((d) => (
            <DimensionCard
              key={`${d.dimension}:${d.decision}:${d.final_level}:${d.final_confidence}:${d.evidence.length}`}
              d={d}
              hint={finalHint(wb, d.dimension)}
              open={open}
              evidence={wb.evidence_items}
              onFocus={setFocus}
              onDecide={(body) =>
                act(() => api<Workbench>(`/evaluations/${wb.id}/dimensions/${d.dimension}/decision`, { method: "POST", body }))
              }
            />
          ))}
          {open && (
            <div className="panel row spread">
              <span className="muted">
                {pending
                  ? `${pending} dimension${pending === 1 ? "" : "s"} still pending.`
                  : "Every dimension is decided. Approving locks scoring and reveals the candidate's identity."}
              </span>
              <button
                className="primary"
                disabled={pending > 0}
                onClick={() => act(() => api<Workbench>(`/evaluations/${wb.id}/approve`, { method: "POST" }))}
              >
                Approve evaluation
              </button>
            </div>
          )}

          {wb.feedback.available && (
            <FeedbackPanel
              fb={wb.feedback}
              open={open}
              onDraft={() => act(() => api<Workbench>(`/evaluations/${wb.id}/feedback/draft`, { method: "POST" }))}
              onSave={(body) => act(() => api<Workbench>(`/evaluations/${wb.id}/feedback`, { method: "PUT", body }))}
              onSend={() => act(() => api<Workbench>(`/evaluations/${wb.id}/feedback/send`, { method: "POST" }))}
              onRetry={() => act(() => api<Workbench>(`/evaluations/${wb.id}/feedback/retry`, { method: "POST" }))}
            />
          )}

          {wb.live_session.available && (
            <LiveSessionPanel
              ls={wb.live_session}
              open={open}
              onPrepare={() => act(() => api<Workbench>(`/evaluations/${wb.id}/live-session/prepare`, { method: "POST" }))}
              onStep2={(body) => act(() => api<Workbench>(`/evaluations/${wb.id}/live-session/step2`, { method: "PUT", body }))}
              onDownload={() =>
                act(() =>
                  download(
                    `/evaluations/${wb.id}/live-session/next-month-file`,
                    wb.live_session.script?.next_month_file.name ?? "next-month.csv",
                  ),
                )
              }
              onNotes={(body) => act(() => api<Workbench>(`/evaluations/${wb.id}/live-session/notes`, { method: "POST", body }))}
              onRedraft={() => act(() => api<Workbench>(`/evaluations/${wb.id}/live-session/draft-scores`, { method: "POST" }))}
              onLock={(body) => act(() => api<Workbench>(`/evaluations/${wb.id}/live-session/lock`, { method: "POST", body }))}
            />
          )}

          {wb.candidate_feedback && (
            <CandidateFeedbackPanel
              key={wb.candidate_feedback.updated_at ?? "new"}
              cf={wb.candidate_feedback}
              onSave={(body) => act(() => api<Workbench>(`/evaluations/${wb.id}/candidate-feedback`, { method: "PUT", body }))}
            />
          )}

          {!wb.live_session.available && <>
          <h2>Live verification</h2>
          <details className="panel">
            <summary>Session guide for {wb.versions.assignment}</summary>
            <dl>
              {SEGMENTS.map((s) => (
                <div key={s}>
                  <dt>{s}</dt>
                  <dd>{wb.verification_guide[s]}</dd>
                </div>
              ))}
            </dl>
          </details>
          {wb.live_notes.map((n) => (
            <div key={n.id} className="panel">
              <code>{n.evidence_ref}</code> <span className="badge">{n.segment}</span>{" "}
              {n.dimension_tags.map((t) => (
                <span key={t} className="badge">
                  {DIMENSION_LABELS[t]}
                </span>
              ))}
              {n.observed_level && <span className="muted"> · observed level {n.observed_level}</span>}
              <p>
                <strong>Q:</strong> {n.question}
              </p>
              <p className="prose">
                <strong>A:</strong> {n.answer_summary}
              </p>
              {n.hints && <p className="muted">Hints given: {n.hints}</p>}
            </div>
          ))}
          {open && <LiveNoteForm onSubmit={(body) => act(() => api(`/evaluations/${wb.id}/live-notes`, { method: "POST", body }))} />}
          </>}

          {wb.overrides.length > 0 && (
            <>
              <h2>Override log</h2>
              <p className="muted">Append-only. Every change keeps the reviewer&apos;s reason.</p>
              <table className="panel">
                <thead>
                  <tr>
                    <th>Dimension</th>
                    <th>Field</th>
                    <th>From → to</th>
                    <th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {wb.overrides.map((o, i) => (
                    <tr key={i}>
                      <td>{DIMENSION_LABELS[o.dimension]}</td>
                      <td>{o.field}</td>
                      <td>
                        {o.from ?? "—"} → {o.to ?? "—"}
                      </td>
                      <td>{o.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </section>

        <aside>
          <h2>Evidence</h2>
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="all">All sources ({wb.evidence_items.length})</option>
            {sources.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          {shown.map((e) => (
            <div key={e.ref} id={`ev-${e.ref}`} className={`panel evidence-item${focus === e.ref ? " focus" : ""}`}>
              <code>{e.ref}</code> <span className="badge">{e.source}</span>
              <div>
                <code>{e.pointer}</code>
              </div>
              <pre className="excerpt">{e.excerpt}</pre>
            </div>
          ))}
        </aside>
      </div>
    </>
  );
}

function finalHint(wb: Workbench, dim: ScoredDimension): string | null {
  if (dim !== "ownership" && dim !== "learning") return null;
  const ls = wb.live_session;
  if (!ls.available) return null;
  const l = ls.l_locked?.[dim];
  if (!l) return "Scoring needs the live session: prepare it, enter the notes and lock the live levels first.";
  if (l.status !== "scored" || !l.level) return "No live evidence for this dimension: it can only be 'not enough evidence'.";
  return `Proposal is the locked live level (L = ${l.level}). The final level can be ${Math.max(1, l.level - 1)}–${Math.min(
    5,
    l.level + 1,
  )}; moving away from L needs a cited written item and a reason.`;
}

type DecisionBody = {
  action: "approve" | "override";
  status?: ScoreStatus;
  level?: number;
  confidence?: Confidence;
  add_evidence?: string[];
  remove_evidence?: string[];
  reason?: string;
};

function DimensionCard({
  d,
  hint,
  open,
  evidence,
  onDecide,
  onFocus,
}: {
  d: DimensionReview;
  hint: string | null;
  open: boolean;
  evidence: EvidenceItem[];
  onDecide: (body: DecisionBody) => void;
  onFocus: (ref: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const cur = {
    status: d.final_status ?? d.proposed_status,
    level: d.final_status ? d.final_level : d.proposed_level,
    confidence: d.final_confidence ?? d.proposed_confidence,
  };
  const [status, setStatus] = useState<ScoreStatus>(cur.status);
  const [level, setLevel] = useState<number>(cur.level ?? 3);
  const [confidence, setConfidence] = useState<Confidence>(cur.confidence);
  const [add, setAdd] = useState("");
  const [remove, setRemove] = useState<string[]>([]);
  const [reason, setReason] = useState("");
  const known = new Set(evidence.map((e) => e.ref));

  function submitOverride(e: React.FormEvent) {
    e.preventDefault();
    const addRefs = add
      .split(/[\s,]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    onDecide({
      action: "override",
      status,
      level: status === "scored" ? level : undefined,
      confidence,
      add_evidence: addRefs,
      remove_evidence: remove,
      reason,
    });
    setEditing(false);
  }

  return (
    <div className="panel">
      <div className="row spread">
        <h3 style={{ margin: 0 }}>{DIMENSION_LABELS[d.dimension]}</h3>
        <span className={`badge${d.decision === "pending" ? "" : " accent"}`}>{d.decision}</span>
      </div>
      <p>
        <span className="muted">Proposal:</span>{" "}
        {d.proposed_status === "scored" ? (
          <>
            <LevelBar level={d.proposed_level} /> level {d.proposed_level}
          </>
        ) : (
          "insufficient evidence"
        )}{" "}
        · <span className={`badge conf-${d.proposed_confidence}`}>{d.proposed_confidence}</span>
        {d.decision !== "pending" && (
          <>
            {" "}
            <span className="muted">→ final:</span>{" "}
            {d.final_status === "scored" ? `level ${d.final_level}` : "insufficient evidence"} ·{" "}
            <span className={`badge conf-${d.final_confidence}`}>{d.final_confidence}</span>
          </>
        )}
      </p>
      {hint && <p className="muted">{hint}</p>}
      {d.proposed_rationale && <p className="prose">{d.proposed_rationale}</p>}
      {d.limitations && <p className="muted">Limitations: {d.limitations}</p>}
      <div>
        {d.evidence.map((c) => (
          <div key={c.ref}>
            <button type="button" className="link" onClick={() => {
              onFocus(c.ref);
              document.getElementById(`ev-${c.ref}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
            }}>
              {c.ref}
            </button>{" "}
            {c.origin === "reviewer" && <span className="badge">reviewer</span>} <span className="muted">{c.note}</span>
          </div>
        ))}
      </div>
      {open && !editing && (
        <div className="row" style={{ marginTop: 8 }}>
          {d.decision !== "overridden" && (
            <button className="primary" onClick={() => onDecide({ action: "approve" })}>
              Approve proposal
            </button>
          )}
          <button onClick={() => setEditing(true)}>Override…</button>
        </div>
      )}
      {open && editing && (
        <form onSubmit={submitOverride}>
          <div className="row">
            <label className="inline">
              Status
              <select value={status} onChange={(e) => setStatus(e.target.value as ScoreStatus)}>
                <option value="scored">scored</option>
                <option value="insufficient_evidence">insufficient evidence</option>
              </select>
            </label>
            {status === "scored" && (
              <label className="inline">
                Level
                <select value={level} onChange={(e) => setLevel(Number(e.target.value))}>
                  {[1, 2, 3, 4, 5].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="inline">
              Confidence
              <select value={confidence} onChange={(e) => setConfidence(e.target.value as Confidence)}>
                <option value="low">low</option>
                <option value="medium">medium</option>
                <option value="high">high (needs live or tests evidence)</option>
              </select>
            </label>
          </div>
          <label>Add evidence (refs, e.g. E3, E12)</label>
          <input type="text" value={add} onChange={(e) => setAdd(e.target.value)} />
          {add
            .split(/[\s,]+/)
            .filter((r) => r && !known.has(r.toUpperCase()))
            .map((r) => (
              <div key={r} className="error">
                Unknown evidence ref {r}
              </div>
            ))}
          {d.evidence.length > 0 && (
            <>
              <label>Remove citations</label>
              {d.evidence.map((c) => (
                <label key={c.ref} className="inline">
                  <input
                    type="checkbox"
                    checked={remove.includes(c.ref)}
                    onChange={(e) => setRemove(e.target.checked ? [...remove, c.ref] : remove.filter((r) => r !== c.ref))}
                  />
                  {c.ref}
                </label>
              ))}
            </>
          )}
          <label>Reason (required, kept in the override log)</label>
          <textarea required value={reason} onChange={(e) => setReason(e.target.value)} style={{ minHeight: 60 }} />
          <div className="row">
            <button type="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
            <button className="primary" type="submit" disabled={!reason.trim()}>
              Save override
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

type LiveNoteBody = {
  segment: Segment;
  question: string;
  answer_summary: string;
  hints?: string;
  dimension_tags: ScoredDimension[];
  observed_level?: number;
  contradicts_submission: boolean;
  contradiction_detail?: string;
};

function LiveNoteForm({ onSubmit }: { onSubmit: (body: LiveNoteBody) => void }) {
  const [segment, setSegment] = useState<Segment>("explain");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [hints, setHints] = useState("");
  const [tags, setTags] = useState<ScoredDimension[]>([]);
  const [observed, setObserved] = useState("");
  const [contradicts, setContradicts] = useState(false);
  const [detail, setDetail] = useState("");

  function submit(e: React.FormEvent) {
    e.preventDefault();
    onSubmit({
      segment,
      question,
      answer_summary: answer,
      hints: hints || undefined,
      dimension_tags: tags,
      observed_level: observed ? Number(observed) : undefined,
      contradicts_submission: contradicts,
      contradiction_detail: contradicts ? detail : undefined,
    });
    setQuestion("");
    setAnswer("");
    setHints("");
    setTags([]);
    setObserved("");
    setContradicts(false);
    setDetail("");
  }

  return (
    <form className="panel" onSubmit={submit}>
      <h3 style={{ marginTop: 0 }}>Add a live-verification note</h3>
      <p className="muted">
        Summarise what the candidate said. No recordings. Judge content only, not accent, confidence or fluency. The
        note becomes citable evidence.
      </p>
      <div className="row">
        <label className="inline">
          Segment
          <select value={segment} onChange={(e) => setSegment(e.target.value as Segment)}>
            {SEGMENTS.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
        <label className="inline">
          Observed level
          <select value={observed} onChange={(e) => setObserved(e.target.value)}>
            <option value="">—</option>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
      </div>
      <label>Question asked</label>
      <input type="text" required value={question} onChange={(e) => setQuestion(e.target.value)} />
      <label>Answer summary</label>
      <textarea required value={answer} onChange={(e) => setAnswer(e.target.value)} style={{ minHeight: 80 }} />
      <label>Hints given (optional)</label>
      <input type="text" value={hints} onChange={(e) => setHints(e.target.value)} />
      <label>Dimensions this informs</label>
      {SCORED_DIMENSIONS.map((d) => (
        <label key={d} className="inline">
          <input
            type="checkbox"
            checked={tags.includes(d)}
            onChange={(e) => setTags(e.target.checked ? [...tags, d] : tags.filter((t) => t !== d))}
          />
          {DIMENSION_LABELS[d]}
        </label>
      ))}
      <label className="inline" style={{ marginTop: 12 }}>
        <input type="checkbox" checked={contradicts} onChange={(e) => setContradicts(e.target.checked)} />
        The answer contradicts the submission
      </label>
      {contradicts && (
        <>
          <label>What was contradicted</label>
          <input type="text" required value={detail} onChange={(e) => setDetail(e.target.value)} />
        </>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <button className="primary" type="submit">
          Save note
        </button>
      </div>
    </form>
  );
}

const FEEDBACK_STATUS: Record<ReviewerFeedback["status"], string> = {
  not_started: "Not started",
  drafted: "Draft: not sent yet",
  sent: "Sent: waiting for the candidate's reply",
  no_reply: "No reply within 48 hours",
  replied: "Replied: waiting for processing",
  processing: "Reading the reply and the new commits",
  processed: "Processed: Learning has a new written-work proposal",
  failed: "Processing failed",
};

type CommentEdit = { kind: CommentKind; body_md: string; expected_note: string; cited_refs: string[] };

function FeedbackPanel({
  fb,
  open,
  onDraft,
  onSave,
  onSend,
  onRetry,
}: {
  fb: ReviewerFeedback;
  open: boolean;
  onDraft: () => void;
  onSave: (body: { comments: CommentEdit[] }) => void;
  onSend: () => void;
  onRetry: () => void;
}) {
  const editable = open && fb.status === "drafted";
  const [edits, setEdits] = useState<CommentEdit[]>(
    (fb.comments ?? []).map((c) => ({ kind: c.kind, body_md: c.body_md, expected_note: c.expected_note, cited_refs: c.cited_refs })),
  );
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    setEdits((fb.comments ?? []).map((c) => ({ kind: c.kind, body_md: c.body_md, expected_note: c.expected_note, cited_refs: c.cited_refs })));
    setDirty(false);
  }, [fb.comments]);
  const change = (i: number, patch: Partial<CommentEdit>) => {
    setEdits(edits.map((c, j) => (j === i ? { ...c, ...patch } : c)));
    setDirty(true);
  };
  const lock = fb.ownership_locked;

  return (
    <>
      <h2>Feedback round</h2>
      <div className="panel">
        <p>
          <span className="badge">{FEEDBACK_STATUS[fb.status]}</span>
          {fb.due_at && fb.status === "sent" && <span className="muted"> · reply window closes {new Date(fb.due_at).toLocaleString()}</span>}
        </p>
        {fb.status === "not_started" ? (
          <>
            <p className="muted">
              Drafting locks the written-work Ownership proposal first, so the comments cannot colour it. The AI drafts three comments
              (a real gap, a pushback where the candidate may be right, a stretch question); you edit and send them.
            </p>
            {open && (
              <button className="primary" onClick={onDraft}>
                Lock Ownership and draft comments
              </button>
            )}
          </>
        ) : (
          <>
            {lock && (
              <p className="muted">
                Written-work Ownership locked {new Date(lock.locked_at).toLocaleString()}:{" "}
                {lock.status === "scored" ? `level ${lock.level}, ${lock.confidence} confidence` : "insufficient evidence"}
                {lock.evidence.length > 0 && ` · cites ${lock.evidence.join(", ")}`}
              </p>
            )}
            {edits.map((c, i) => {
              const row = fb.comments![i];
              return (
                <div key={c.kind} className="panel">
                  <h3 style={{ marginTop: 0 }}>
                    R{i + 1}. {row.label}
                  </h3>
                  {editable ? (
                    <>
                      <label htmlFor={`fb-${c.kind}`}>Comment the candidate sees</label>
                      <textarea id={`fb-${c.kind}`} rows={4} value={c.body_md} onChange={(e) => change(i, { body_md: e.target.value })} />
                      <label htmlFor={`fb-refs-${c.kind}`}>Evidence it points at (refs, comma-separated)</label>
                      <input
                        id={`fb-refs-${c.kind}`}
                        value={c.cited_refs.join(", ")}
                        onChange={(e) =>
                          change(i, {
                            cited_refs: e.target.value
                              .split(",")
                              .map((r) => r.trim())
                              .filter(Boolean),
                          })
                        }
                      />
                      <label htmlFor={`fb-note-${c.kind}`}>Private expected-response note (what a 3 and a 5 would look like)</label>
                      <textarea id={`fb-note-${c.kind}`} rows={2} value={c.expected_note} onChange={(e) => change(i, { expected_note: e.target.value })} />
                    </>
                  ) : (
                    <>
                      <p style={{ whiteSpace: "pre-wrap" }}>{c.body_md}</p>
                      <p className="muted">
                        Expected: {c.expected_note || "—"}
                        {c.cited_refs.length > 0 && ` · points at ${c.cited_refs.join(", ")}`}
                      </p>
                      {row.reply_md && (
                        <p style={{ whiteSpace: "pre-wrap" }}>
                          <strong>Reply:</strong> {row.reply_md}
                        </p>
                      )}
                    </>
                  )}
                </div>
              );
            })}
            {fb.learning_note && (
              <div className="panel">
                <h3 style={{ marginTop: 0 }}>Learning note</h3>
                <p>
                  <strong>Changed:</strong> {fb.learning_note.changed}
                  <br />
                  <strong>Learned:</strong> {fb.learning_note.learned}
                  <br />
                  <strong>Differently next time:</strong> {fb.learning_note.differently}
                </p>
              </div>
            )}
            {fb.part2_commit_sha && (
              <p className="muted">
                Part 1 {fb.part1_commit_sha?.slice(0, 7)} → Part 2 {fb.part2_commit_sha.slice(0, 7)}, compared as text (nothing run).
                {fb.history_rewritten && " The Part 1 commit is not in the new history; the two snapshots were compared instead. Not held against the candidate."}
              </p>
            )}
            {fb.status === "failed" && (
              <p>
                <span className="muted">{fb.status_detail} </span>
                {open && <button onClick={onRetry}>Retry processing</button>}
              </p>
            )}
            {editable && (
              <div className="row">
                <button disabled={!dirty} onClick={() => onSave({ comments: edits })}>
                  Save edits
                </button>
                <button onClick={onDraft}>Redraft with AI</button>
                <button
                  className="primary"
                  disabled={dirty}
                  title={dirty ? "Save your edits first" : undefined}
                  onClick={() => {
                    if (window.confirm("Send these three comments? The candidate gets 48 hours to reply, and they can no longer be edited.")) onSend();
                  }}
                >
                  Send to candidate
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
