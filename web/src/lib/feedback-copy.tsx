// The candidate's own feedback copy: the reviewer's notes, what the next level looks like, and
// their feedback round. Shown only on the candidate's released report.
import type { FeedbackCopy } from "./api";
import { Markdown } from "./markdown";
import { LevelBar } from "./report";

export function FeedbackCopyView({ copy }: { copy: FeedbackCopy }) {
  return (
    <div className="panel">
      <h3 style={{ marginTop: 0 }}>Your feedback</h3>
      <p className="muted">{copy.note}</p>
      {copy.readiness.map((r) => (
        <div key={r.dimension} className="panel">
          <h4 style={{ marginTop: 0 }}>
            {r.name}{" "}
            {r.status === "scored" ? (
              <span className="muted">
                <LevelBar level={r.level} /> {r.level} · {r.level_label}
              </span>
            ) : (
              <span className="muted">not enough evidence to score</span>
            )}
          </h4>
          {r.did_well && (
            <>
              <strong>What you did well</strong>
              <p>{r.did_well}</p>
            </>
          )}
          {r.work_on && (
            <>
              <strong>What to work on next</strong>
              <p>{r.work_on}</p>
            </>
          )}
          {r.next_level && (
            <>
              <strong>
                What level {r.next_level.level} ({r.next_level.label}) looks like in written work
              </strong>
              <p className="muted">{r.next_level.looks_like}</p>
            </>
          )}
        </div>
      ))}
      {copy.feedback_round && (
        <details>
          <summary>The review comments you received, and your replies</summary>
          {copy.feedback_round.comments.map((c) => (
            <div key={c.ordinal} className="panel">
              <span className="badge">{c.label}</span>
              <Markdown source={c.body_md} />
              <strong>Your reply</strong>
              <p className={c.reply_md ? "" : "muted"}>{c.reply_md ?? "No reply was sent."}</p>
            </div>
          ))}
          {copy.feedback_round.learning_note && (
            <div className="panel">
              <strong>Your learning note</strong>
              <ul>
                <li>Changed: {copy.feedback_round.learning_note.changed}</li>
                <li>Learned: {copy.feedback_round.learning_note.learned}</li>
                <li>Would do differently: {copy.feedback_round.learning_note.differently}</li>
              </ul>
            </div>
          )}
        </details>
      )}
    </div>
  );
}
