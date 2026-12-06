"use client";

// The reviewer writes the candidate's own feedback copy: one "did well" and one "work on next"
// per readiness behaviour. A person writes it (no AI draft). Required before release.
import { useState } from "react";
import {
  DIMENSION_LABELS,
  type FeedbackCopyItems,
  READINESS_DIMENSIONS,
  type ReviewerFeedbackCopy,
} from "@/lib/api";

const EMPTY: FeedbackCopyItems = {
  ownership: { did_well: "", work_on: "" },
  learning: { did_well: "", work_on: "" },
};

export function CandidateFeedbackPanel({
  cf,
  onSave,
}: {
  cf: ReviewerFeedbackCopy;
  onSave: (body: { items: FeedbackCopyItems }) => void;
}) {
  const [items, setItems] = useState<FeedbackCopyItems>(cf.items ?? EMPTY);
  const complete = READINESS_DIMENSIONS.every((d) => items[d].did_well.trim() && items[d].work_on.trim());
  const set = (d: (typeof READINESS_DIMENSIONS)[number], field: "did_well" | "work_on", value: string) =>
    setItems({ ...items, [d]: { ...items[d], [field]: value } });

  return (
    <>
      <h2>Feedback for the candidate</h2>
      <div className="panel">
        <p className="muted">
          The candidate sees this with their released report, next to what the next level looks like and their
          feedback round. Write about this piece of work, in plain words. They cannot see evidence labels like E3,
          your notes or the interview notes. {cf.required_for_release && "Required before the report is released."}
        </p>
        {cf.items ? (
          <p className="muted">
            Saved{cf.updated_at ? ` ${new Date(cf.updated_at).toLocaleString()}` : ""}.
            {cf.editable ? " You can edit it until release." : " Locked: the report is released."}
          </p>
        ) : (
          <p>
            <span className="badge">not written yet</span>
          </p>
        )}
        {READINESS_DIMENSIONS.map((d) => (
          <fieldset key={d} disabled={!cf.editable}>
            <legend>{DIMENSION_LABELS[d]}</legend>
            <label>
              What they did well
              <textarea
                rows={2}
                maxLength={1500}
                value={items[d].did_well}
                onChange={(e) => set(d, "did_well", e.target.value)}
              />
            </label>
            <label>
              What to work on next
              <textarea
                rows={2}
                maxLength={1500}
                value={items[d].work_on}
                onChange={(e) => set(d, "work_on", e.target.value)}
              />
            </label>
          </fieldset>
        ))}
        {cf.editable && (
          <button className="primary" disabled={!complete} onClick={() => onSave({ items })}>
            Save feedback for the candidate
          </button>
        )}
      </div>
    </>
  );
}
