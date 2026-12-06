"use client";

import { useState } from "react";
import {
  type Confidence,
  type LiveLevel,
  type LiveNotes,
  type LockedProposal,
  type ReviewerLiveSession,
  type ScoreStatus,
  type YesPartlyNo,
} from "@/lib/api";

type Dim = "ownership" | "learning";
const DIMS: Dim[] = ["ownership", "learning"];
const DIM_NAME: Record<Dim, string> = { ownership: "Ownership", learning: "Learning" };

const STATUS: Record<ReviewerLiveSession["status"], string> = {
  not_started: "Not prepared",
  prepared: "Prepared: run the call, then enter the notes",
  notes_recorded: "Notes recorded: check and lock the live levels",
  locked: "Live levels locked",
};

export type LockBody = Partial<Record<Dim, { status?: ScoreStatus; level?: number; confidence?: Confidence; reason?: string }>>;

export function LiveSessionPanel({
  ls,
  open,
  onPrepare,
  onStep2,
  onDownload,
  onNotes,
  onRedraft,
  onLock,
}: {
  ls: ReviewerLiveSession;
  open: boolean;
  onPrepare: () => void;
  onStep2: (body: { row: number; rule: number; reason: string }) => void;
  onDownload: () => void;
  onNotes: (body: LiveNotes) => void;
  onRedraft: () => void;
  onLock: (body: LockBody) => void;
}) {
  return (
    <>
      <h2>Live session</h2>
      <div className="panel">
        <p>
          <span className="badge">{STATUS[ls.status]}</span>
          {ls.kit && <span className="muted"> · kit {ls.kit}</span>}
        </p>
        <p className="muted">
          30 minutes on a video call, run from the script. Nothing is recorded; only your notes are kept, with names removed. The AI
          drafts the live levels from the notes alone, you lock them, and each final readiness score can move at most one level from
          the live level, using cited written evidence.
        </p>
        <WrittenLocks ownership={ls.ownership_locked} learning={ls.learning_locked} />
        {ls.status === "not_started" &&
          (ls.blocker ? (
            <p className="muted">Not yet: {ls.blocker}.</p>
          ) : (
            open && (
              <button className="primary" onClick={onPrepare}>
                Lock written Learning and prepare the script
              </button>
            )
          ))}
      </div>

      {ls.step2 && <Step2Card ls={ls} editable={open && ls.status === "prepared"} onSave={onStep2} />}
      {ls.script && <Script ls={ls} startOpen={ls.status === "prepared"} onDownload={onDownload} />}
      {ls.status === "prepared" && open && <NotesForm row={ls.step2!.row} onSubmit={onNotes} />}
      {ls.notes && <NotesView notes={ls.notes} />}
      {ls.status === "notes_recorded" && ls.l_draft && (
        <LockForm draft={ls.l_draft} open={open} onRedraft={onRedraft} onLock={onLock} />
      )}
      {ls.status === "locked" && ls.l_locked && (
        <div className="panel">
          <h3 style={{ marginTop: 0 }}>Locked live levels</h3>
          <table>
            <thead>
              <tr>
                <th>Dimension</th>
                <th>Written (W, locked earlier)</th>
                <th>Live (L)</th>
                <th>Final may be</th>
              </tr>
            </thead>
            <tbody>
              {DIMS.map((d) => {
                const w = d === "ownership" ? ls.ownership_locked : ls.learning_locked;
                const l = ls.l_locked![d];
                return (
                  <tr key={d}>
                    <td>{DIM_NAME[d]}</td>
                    <td>{w ? levelText(w.status, w.level) : "—"}</td>
                    <td>
                      {levelText(l.status, l.level)} · {l.confidence} · cites {l.evidence.join(", ") || "—"}
                      {l.changed_from_draft && <span className="muted"> (changed from the draft: {l.reason})</span>}
                    </td>
                    <td>
                      {l.status === "scored" && l.level
                        ? [l.level - 1, l.level, l.level + 1].filter((n) => n >= 1 && n <= 5).join(", ")
                        : "not enough evidence only"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="muted">
            Moving away from L needs a cited written item, and written work can raise a score only where the notes show they understood
            that piece of work in the call.
          </p>
        </div>
      )}
    </>
  );
}

function levelText(status: ScoreStatus, level: number | null) {
  return status === "scored" ? `level ${level}` : "not enough evidence";
}

function WrittenLocks({ ownership, learning }: { ownership: LockedProposal | null; learning?: LockedProposal }) {
  const line = (name: string, w: LockedProposal | null | undefined, when: string) =>
    w ? (
      <li>
        Written {name} locked {new Date(w.locked_at).toLocaleString()}: {levelText(w.status, w.level)}, {w.confidence} confidence
        {w.evidence.length > 0 && ` · cites ${w.evidence.join(", ")}`}
      </li>
    ) : (
      <li className="muted">
        Written {name}: locks {when}
      </li>
    );
  return (
    <ul>
      {line("Ownership", ownership, "when the feedback comments are drafted")}
      {line("Learning", learning, "when the live session is prepared")}
    </ul>
  );
}

function Step2Card({
  ls,
  editable,
  onSave,
}: {
  ls: ReviewerLiveSession;
  editable: boolean;
  onSave: (body: { row: number; rule: number; reason: string }) => void;
}) {
  const s = ls.step2!;
  const [editing, setEditing] = useState(false);
  const [row, setRow] = useState(String(s.row));
  const [rule, setRule] = useState(String(s.rule));
  const [reason, setReason] = useState("");
  const source = { ai: "AI suggestion", fallback: "kit default (the AI suggestion failed)", reviewer: "chosen by a reviewer" }[s.source];
  return (
    <div className="panel">
      <h3 style={{ marginTop: 0 }}>Step 2 row: {s.row}</h3>
      <p>
        Read out: <strong>&ldquo;{s.sentence}&rdquo;</strong>
      </p>
      <p className="muted">
        Rule {s.rule} ({source}): {s.rule_text}
        <br />
        Why: {s.reason}
        {s.excluded_rows.length > 0 && <> · Never rows {s.excluded_rows.join(", ")} (Comment 1 was about them).</>}
      </p>
      {editable && !editing && <button onClick={() => setEditing(true)}>Change the row…</button>}
      {editable && editing && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onSave({ row: Number(row), rule: Number(rule), reason });
            setEditing(false);
          }}
        >
          <label htmlFor="ls-row">Row (only rows with a checked factual sentence)</label>
          <select id="ls-row" value={row} onChange={(e) => setRow(e.target.value)}>
            {Object.entries(ls.row_choices ?? {}).map(([n, sentence]) => (
              <option key={n} value={n}>
                {sentence}
              </option>
            ))}
          </select>
          <label htmlFor="ls-rule">Rule that applies</label>
          <select id="ls-rule" value={rule} onChange={(e) => setRule(e.target.value)}>
            <option value="1">1: their output disagrees with the key on a top-3 count</option>
            <option value="2">2: tests a checkable claim in their written work</option>
            <option value="3">3: output matches the key; hardest row for their method</option>
          </select>
          <label htmlFor="ls-reason">Why (required)</label>
          <textarea id="ls-reason" required value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="row">
            <button type="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
            <button className="primary" type="submit" disabled={!reason.trim()}>
              Save row
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function Script({ ls, startOpen, onDownload }: { ls: ReviewerLiveSession; startOpen: boolean; onDownload: () => void }) {
  const sc = ls.script!;
  return (
    <details className="panel" open={startOpen}>
      <summary>
        Interviewer script ({sc.script_version}, {sc.duration_minutes} minutes)
      </summary>
      <h4>Rules for the interviewer</h4>
      <ul>
        {sc.interviewer_rules.map((r) => (
          <li key={r}>{r}</li>
        ))}
        <li>Never ask about: {sc.never_ask}</li>
        <li>Don&apos;t write down: {sc.dont_write_down}</li>
      </ul>
      <h4>Minute 0–2: opening</h4>
      <blockquote>{sc.opening}</blockquote>
      {sc.steps.map((s) => (
        <div key={s.code}>
          <h4>
            Minute {s.minutes}: {s.code} &ldquo;{s.title}&rdquo;
            {s.feeds.length > 0 ? ` → ${s.feeds.map((f) => DIM_NAME[f]).join(" and ")}` : " (context)"}
          </h4>
          {s.read_out.map((t) => (
            <blockquote key={t}>{t}</blockquote>
          ))}
          {s.paste_into_chat && (
            <p>
              Paste into the call chat: {s.paste_into_chat}{" "}
              <button type="button" onClick={onDownload}>
                Download {sc.next_month_file.name}
              </button>
            </p>
          )}
          {s.probes && <p className="muted">Allowed probes: {s.probes}</p>}
          {s.note_down && <p className="muted">Note down: {s.note_down}</p>}
          {Object.keys(s.signs).length > 0 && (
            <ul className="muted">
              {(["weak", "typical", "strong"] as const).map((k) => s.signs[k] && <li key={k}>{k}: {s.signs[k]}</li>)}
            </ul>
          )}
          {s.technical_problem && <p className="muted">{s.technical_problem}</p>}
        </div>
      ))}
      <details>
        <summary>Reviewer-only key for the next-month file (read after the call; never hint at it)</summary>
        <p className="prose">{sc.next_month_key}</p>
      </details>
    </details>
  );
}

const EMPTY_NOTES: LiveNotes = {
  step1: { user_named: "", top_asks: "", northwind_mentioned: null },
  step2: { shown: "", where_looked: "", found_in_code: "partly", unverified_claims: "" },
  step3: {
    ran_on_new_file: "yes",
    what_broke: "",
    other_noticed: "",
    enterprise_decision: "",
    checked_after: null,
    ai_use: "",
    tell_head_of_product: "",
  },
  step4: { differently: "", bq_example: "" },
  timing: "",
  technical_problem: "",
};

function NotesForm({ row, onSubmit }: { row: number; onSubmit: (body: LiveNotes) => void }) {
  const [n, setN] = useState<LiveNotes>(EMPTY_NOTES);
  const set = <K extends keyof LiveNotes>(k: K, patch: Partial<LiveNotes[K]> | string) =>
    setN({ ...n, [k]: typeof patch === "string" ? patch : { ...(n[k] as object), ...patch } });
  const text = (id: string, label: string, value: string, onChange: (v: string) => void, required = false) => (
    <>
      <label htmlFor={id}>
        {label}
        {required && " (required)"}
      </label>
      <textarea id={id} rows={2} required={required} value={value} onChange={(e) => onChange(e.target.value)} />
    </>
  );
  const ypn = (id: string, label: string, value: YesPartlyNo | null, onChange: (v: YesPartlyNo) => void) => (
    <label className="inline" htmlFor={id}>
      {label}
      <select id={id} value={value ?? ""} onChange={(e) => onChange(e.target.value as YesPartlyNo)}>
        {value === null && <option value="">—</option>}
        <option value="yes">yes</option>
        <option value="partly">partly</option>
        <option value="no">no</option>
      </select>
    </label>
  );
  return (
    <form
      className="panel"
      onSubmit={(e) => {
        e.preventDefault();
        if (window.confirm("Save the notes? They become evidence and can't be edited, and the AI drafts the live levels from them.")) onSubmit(n);
      }}
    >
      <h3 style={{ marginTop: 0 }}>Interviewer notes</h3>
      <p className="muted">
        Close to their words; what they said and did, not your opinion. Replace names with [removed] (the candidate&apos;s name is removed
        automatically too). Don&apos;t score.
      </p>

      <h4>Step 1: show me what you built (context)</h4>
      {text("n1-user", "The user they named", n.step1.user_named, (v) => set("step1", { user_named: v }))}
      {text("n1-asks", "The top 3 asks they showed", n.step1.top_asks, (v) => set("step1", { top_asks: v }))}
      <label className="inline" htmlFor="n1-nw">
        Northwind mentioned?
        <select
          id="n1-nw"
          value={n.step1.northwind_mentioned ?? ""}
          onChange={(e) => set("step1", { northwind_mentioned: (e.target.value || null) as "yes" | "no" | null })}
        >
          <option value="">—</option>
          <option value="yes">yes</option>
          <option value="no">no</option>
        </select>
      </label>

      <h4>Step 2: prove one number (row {row})</h4>
      {text("n2-shown", "What they showed, close to their words", n.step2.shown, (v) => set("step2", { shown: v }), true)}
      {text("n2-where", "Where they looked (data, code, output, AI)", n.step2.where_looked, (v) => set("step2", { where_looked: v }))}
      {ypn("n2-found", "Found it in their own code?", n.step2.found_in_code, (v) => set("step2", { found_in_code: v }))}
      {text(
        "n2-claims",
        "Anything they said they'd checked that turned out not to be true (raises a flag)",
        n.step2.unverified_claims,
        (v) => set("step2", { unverified_claims: v }),
      )}

      <h4>Step 3: a new requirement</h4>
      <label className="inline" htmlFor="n3-ran">
        Ran it on the new file?
        <select
          id="n3-ran"
          value={n.step3.ran_on_new_file}
          onChange={(e) => set("step3", { ran_on_new_file: e.target.value as LiveNotes["step3"]["ran_on_new_file"] })}
        >
          <option value="yes">yes</option>
          <option value="no">no</option>
          <option value="technical_problem">couldn&apos;t: a technical problem outside their code</option>
        </select>
      </label>
      {text("n3-broke", "What broke, and did they notice?", n.step3.what_broke, (v) => set("step3", { what_broke: v }))}
      {text("n3-other", "Anything else they noticed in the new file", n.step3.other_noticed, (v) => set("step3", { other_noticed: v }))}
      {text("n3-ent", "Their Enterprise decision, and the reason they gave", n.step3.enterprise_decision, (v) =>
        set("step3", { enterprise_decision: v }),
      )}
      {ypn("n3-checked", "Checked the result after the change?", n.step3.checked_after, (v) => set("step3", { checked_after: v }))}
      {text("n3-ai", "How they used AI, and whether they looked at what it produced", n.step3.ai_use, (v) => set("step3", { ai_use: v }))}
      {text("n3-tell", "What they said they'd tell the head of product", n.step3.tell_head_of_product, (v) =>
        set("step3", { tell_head_of_product: v }),
      )}

      <h4>Step 4: looking back</h4>
      {text("n4-diff", "One thing they'd do differently, close to their words", n.step4.differently, (v) => set("step4", { differently: v }), true)}
      {text("n4-bq", "The fixed question: the example, what they did, the result", n.step4.bq_example, (v) => set("step4", { bq_example: v }), true)}

      <h4>Timing and problems</h4>
      {text("n-timing", "Anything that ran over", n.timing, (v) => set("timing", v))}
      {text(
        "n-tech",
        "Technical problem (required if their tool couldn't run)",
        n.technical_problem,
        (v) => set("technical_problem", v),
        n.step3.ran_on_new_file === "technical_problem",
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <button className="primary" type="submit">
          Save notes and draft live levels
        </button>
      </div>
    </form>
  );
}

function NotesView({ notes }: { notes: NonNullable<ReviewerLiveSession["notes"]> }) {
  return (
    <details className="panel">
      <summary>Recorded notes · evidence {Object.entries(notes.evidence_refs).map(([k, v]) => `${k} ${v}`).join(", ")}</summary>
      <dl>
        <dt>Step 2</dt>
        <dd>
          {notes.step2.shown} (found in own code: {notes.step2.found_in_code})
          {notes.step2.unverified_claims && <> · Contradicted: {notes.step2.unverified_claims}</>}
        </dd>
        <dt>Step 3</dt>
        <dd>
          Ran: {notes.step3.ran_on_new_file} · {notes.step3.what_broke} {notes.step3.enterprise_decision}
        </dd>
        <dt>Step 4</dt>
        <dd>
          {notes.step4.differently} · {notes.step4.bq_example}
        </dd>
      </dl>
    </details>
  );
}

function LockForm({
  draft,
  open,
  onRedraft,
  onLock,
}: {
  draft: Record<Dim, LiveLevel>;
  open: boolean;
  onRedraft: () => void;
  onLock: (body: LockBody) => void;
}) {
  const [changes, setChanges] = useState<LockBody>({});
  const set = (d: Dim, patch: NonNullable<LockBody[Dim]>) => setChanges({ ...changes, [d]: { ...changes[d], ...patch } });
  const missingReason = DIMS.some((d) => {
    const c = changes[d];
    if (!c) return false;
    const l = draft[d];
    const status = c.status ?? l.status;
    const level = status === "scored" ? (c.level ?? l.level) : null;
    const confidence = c.confidence ?? (status === "insufficient_evidence" ? "low" : l.confidence);
    const changed = status !== l.status || level !== l.level || confidence !== l.confidence;
    return changed && !c.reason?.trim();
  });
  return (
    <div className="panel">
      <h3 style={{ marginTop: 0 }}>Live levels (L): AI draft from the notes only</h3>
      {DIMS.map((d) => {
        const l = draft[d];
        const c = changes[d] ?? {};
        const status = c.status ?? l.status;
        return (
          <div key={d} className="panel">
            <strong>{DIM_NAME[d]}</strong>: {levelText(l.status, l.level)} · <span className={`badge conf-${l.confidence}`}>{l.confidence}</span>
            {l.evidence.length > 0 && <span className="muted"> · cites {l.evidence.map((e) => e.ref).join(", ")}</span>}
            {l.rationale && <p className="prose">{l.rationale}</p>}
            {l.limitations && <p className="muted">Limitations: {l.limitations}</p>}
            {open && (
              <div className="row">
                <label className="inline">
                  Status
                  <select value={status} onChange={(e) => set(d, { status: e.target.value as ScoreStatus })}>
                    <option value="scored">scored</option>
                    <option value="insufficient_evidence">not enough evidence</option>
                  </select>
                </label>
                {status === "scored" && (
                  <label className="inline">
                    Level
                    <select value={c.level ?? l.level ?? 3} onChange={(e) => set(d, { level: Number(e.target.value) })}>
                      {[1, 2, 3, 4, 5].map((n) => (
                        <option key={n}>{n}</option>
                      ))}
                    </select>
                  </label>
                )}
                <label className="inline">
                  Confidence
                  <select value={c.confidence ?? l.confidence} onChange={(e) => set(d, { confidence: e.target.value as Confidence })}>
                    <option value="low">low</option>
                    <option value="medium">medium</option>
                  </select>
                </label>
                <input
                  type="text"
                  placeholder="Reason, if you change the draft"
                  value={c.reason ?? ""}
                  onChange={(e) => set(d, { reason: e.target.value })}
                />
              </div>
            )}
          </div>
        );
      })}
      {open && (
        <div className="row">
          <button onClick={onRedraft}>Redraft with AI</button>
          <button
            className="primary"
            disabled={missingReason}
            title={missingReason ? "Give a reason for each change" : undefined}
            onClick={() => {
              if (window.confirm("Lock the live levels? They become the readiness proposals and can't change afterwards.")) onLock(changes);
            }}
          >
            Lock live levels
          </button>
        </div>
      )}
    </div>
  );
}
