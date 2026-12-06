"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import { ApiError, api, type LearningNote, type PortalView } from "@/lib/api";
import { Markdown } from "@/lib/markdown";
import { ErrorBox } from "@/lib/ui";

export default function CandidatePortal({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const base = `/c/${encodeURIComponent(token)}`;
  const [view, setView] = useState<PortalView | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [agree, setAgree] = useState(false);
  const [retain, setRetain] = useState(false);
  const [repo, setRepo] = useState("");
  const [writeup, setWriteup] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [note, setNote] = useState<LearningNote>({ changed: "", learned: "", differently: "" });
  const [sameRepo, setSameRepo] = useState(false);

  const load = useCallback(() => {
    api<PortalView>(base, { auth: false }).then(setView).catch(setError);
  }, [base]);
  useEffect(load, [load]);

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      load();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const consent = () =>
    act(async () => {
      const v = view!.notice.version;
      await api(`${base}/consent`, { method: "POST", auth: false, body: { purpose: "assessment", granted: true, notice_version: v } });
      await api(`${base}/consent`, { method: "POST", auth: false, body: { purpose: "retention", granted: retain, notice_version: v } });
    });
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    act(() =>
      api(`${base}/submission`, {
        method: "POST",
        auth: false,
        body: { repo_url: repo, writeup_md: writeup, followup_answers: answers, confirms_decisions_and_ai_usage: confirm },
      }),
    );
  };
  const reply = (e: React.FormEvent) => {
    e.preventDefault();
    act(() =>
      api(`${base}/feedback-reply`, {
        method: "POST",
        auth: false,
        body: { replies, learning_note: note, confirms_same_repo: sameRepo },
      }),
    );
  };
  const withdraw = () => {
    if (window.confirm("Withdraw from this assessment? Your submission will be removed from the employer's view.")) {
      act(() => api(`${base}/withdraw`, { method: "POST", auth: false }));
    }
  };

  if (error instanceof ApiError && error.status === 404) return <p>This link is not valid. Please check it with the employer.</p>;
  if (!view) return error ? <ErrorBox error={error} /> : <p className="muted">Loading…</p>;

  const a = view.assignment;
  return (
    <>
      <h1>{a.title}</h1>
      <p className="muted">
        {view.employer} · {view.role_title} · time box {a.time_box_minutes} minutes · link expires{" "}
        {new Date(view.expires_at).toLocaleDateString()}
      </p>
      <ErrorBox error={error} />

      {view.status === "expired" && <div className="notice">This invitation has expired. Contact the employer for a new link.</div>}
      {view.status === "withdrawn" && <div className="notice">You have withdrawn from this assessment.</div>}
      {view.status === "submitted" && (
        <div className="notice">
          Submitted {view.submitted_at && new Date(view.submitted_at).toLocaleString()}. A human reviewer checks every
          AI-proposed score before the employer sees a report.
        </div>
      )}
      {view.report_released && view.status === "submitted" && (
        <div className="panel">
          Your capability report is ready. <Link href={`${base}/report`}>Read your report →</Link>
        </div>
      )}

      {view.status === "invited" && (
        <div className="panel">
          <Markdown source={view.notice.body_md} />
          <p className="muted">Notice version {view.notice.version}</p>
          <label className="inline">
            <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} />I agree to my submission
            being assessed as described and shared with {view.employer} (required to take part).
          </label>
          <br />
          <label className="inline">
            <input type="checkbox" checked={retain} onChange={(e) => setRetain(e.target.checked)} />
            Optional: keep my report longer so I can reuse it for future roles.
          </label>
          <p>
            <button className="primary" disabled={!agree || busy} onClick={consent}>
              Start
            </button>
          </p>
        </div>
      )}

      {view.status === "submitted" && view.feedback && (
        <form className="panel" onSubmit={reply}>
          <h2 style={{ marginTop: 0 }}>Part 2: three review comments</h2>
          {view.feedback.status === "open" && (
            <p className="muted">
              About 20 minutes, any time before {new Date(view.feedback.due_at).toLocaleString()}. Only the first comment needs a code
              change: push new commits to the same repository (no force-push, rebase or amend) and paste the updated output for the
              provided CSV into your README. Agreeing or disagreeing with the pushback scores the same; your reasons are what matter.
              When you reply inside the window is never looked at.
            </p>
          )}
          {view.feedback.status === "closed" && <div className="notice">The 48-hour reply window has closed.</div>}
          {view.feedback.status === "replied" && <div className="notice">Thanks, your reply is in. A human reviewer reads it.</div>}
          {view.feedback.comments.map((c) => (
            <div key={c.id}>
              <Markdown source={c.body_md} />
              {view.feedback!.status === "open" ? (
                <>
                  <label htmlFor={`r-${c.id}`}>Your reply</label>
                  <textarea
                    id={`r-${c.id}`}
                    required
                    rows={c.kind === "gap" ? 4 : 3}
                    value={replies[c.id] ?? ""}
                    onChange={(e) => setReplies({ ...replies, [c.id]: e.target.value })}
                  />
                </>
              ) : (
                c.reply_md && <p style={{ whiteSpace: "pre-wrap" }}>{c.reply_md}</p>
              )}
            </div>
          ))}
          {view.feedback.status === "open" && (
            <>
              <h3>Learning note (one line each)</h3>
              {(
                [
                  ["changed", "What I changed"],
                  ["learned", "What I learned"],
                  ["differently", "What I'd do differently next time"],
                ] as const
              ).map(([key, label]) => (
                <div key={key}>
                  <label htmlFor={`ln-${key}`}>{label}</label>
                  <input id={`ln-${key}`} required value={note[key]} onChange={(e) => setNote({ ...note, [key]: e.target.value })} />
                </div>
              ))}
              <label className="inline" style={{ marginTop: 8 }}>
                <input type="checkbox" checked={sameRepo} onChange={(e) => setSameRepo(e.target.checked)} />
                My changes are new commits on the same repository I submitted in Part 1.
              </label>
              <p>
                <button className="primary" type="submit" disabled={busy}>
                  Send my reply
                </button>
              </p>
            </>
          )}
        </form>
      )}

      {(view.status === "started" || view.status === "submitted") && (
        <div className="panel">
          <h2 style={{ marginTop: 0 }}>Brief</h2>
          <Markdown source={a.brief_md} />
        </div>
      )}

      {view.status === "started" && (
        <form className="panel" onSubmit={submit}>
          <h2 style={{ marginTop: 0 }}>Submit your work</h2>
          <label htmlFor="repo">Public GitHub repository URL</label>
          <input id="repo" type="url" required placeholder="https://github.com/you/your-repo" value={repo} onChange={(e) => setRepo(e.target.value)} />
          <label className="inline" style={{ marginTop: 8 }}>
            <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
            The repo includes my decision notes (DECISIONS.md) and AI-usage notes (AI_USAGE.md), or equivalent.
          </label>
          <label htmlFor="writeup">Write-up: key decisions, trade-offs and how you used AI tools</label>
          <textarea id="writeup" required minLength={50} rows={10} value={writeup} onChange={(e) => setWriteup(e.target.value)} />
          <h2>Follow-up questions</h2>
          {view.followups.map((f) => (
            <div key={f.id}>
              <label htmlFor={`f-${f.id}`}>{f.text}</label>
              <textarea id={`f-${f.id}`} required rows={4} value={answers[f.id] ?? ""} onChange={(e) => setAnswers({ ...answers, [f.id]: e.target.value })} />
            </div>
          ))}
          <p className="muted">Your code is read, never run. Your name and email are never sent to the AI model.</p>
          <button className="primary" type="submit" disabled={busy}>
            Submit
          </button>
        </form>
      )}

      {["invited", "started", "submitted"].includes(view.status) && (
        <p>
          <button onClick={withdraw} disabled={busy}>
            Withdraw from this assessment
          </button>
        </p>
      )}
    </>
  );
}
