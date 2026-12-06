"use client";

// After the hire: mark a released candidate as hired, then the 30/60/90-day check-ins on the same
// readiness behaviours. Outcome data only: never shown to the candidate and never changes the report.
import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type CheckinForm, type Outcome, type ReadinessDimension } from "@/lib/api";
import { LevelBar } from "@/lib/report";
import { ErrorBox } from "@/lib/ui";

const NOT_SEEN = "not_seen";

export function AfterHirePanel({ evaluationId, isAdmin }: { evaluationId: string; isAdmin: boolean }) {
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [hidden, setHidden] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [startedOn, setStartedOn] = useState("");

  const load = useCallback(() => {
    api<Outcome | null>(`/evaluations/${evaluationId}/outcome`)
      .then((o) => (o ? setOutcome(o) : setHidden(true)))
      .catch((e) => (e instanceof ApiError && e.status === 403 ? setHidden(true) : setError(e)));
  }, [evaluationId]);
  useEffect(load, [load]);

  async function post(path: string, body: unknown) {
    setError(null);
    try {
      setOutcome(await api<Outcome>(`/evaluations/${evaluationId}/${path}`, { method: "POST", body }));
    } catch (e) {
      setError(e);
    }
  }

  if (hidden) return null;
  if (!outcome) return error ? <ErrorBox error={error} /> : null;
  return (
    <div className="panel">
      <h3 style={{ marginTop: 0 }}>After the hire: {outcome.form.title}</h3>
      <p className="muted">{outcome.form.purpose}</p>
      <ErrorBox error={error} />
      {!outcome.hire ? (
        outcome.can_mark_hired && isAdmin ? (
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              post("hire", { started_on: startedOn });
            }}
          >
            <label>
              Hired? Start date{" "}
              <input type="date" required value={startedOn} onChange={(e) => setStartedOn(e.target.value)} />
            </label>
            <button className="primary" disabled={!startedOn}>
              Mark as hired
            </button>
          </form>
        ) : (
          <p className="muted">Not marked as hired.</p>
        )
      ) : (
        <>
          <p>
            Started {outcome.hire.started_on}. Assessed: Ownership {outcome.assessed.ownership ?? "–"}, Learning{" "}
            {outcome.assessed.learning ?? "–"}.
          </p>
          <table>
            <thead>
              <tr>
                <th>Check-in</th>
                <th>Due</th>
                <th>Status</th>
                <th>Ownership</th>
                <th>Learning</th>
              </tr>
            </thead>
            <tbody>
              {outcome.checkpoints.map((c) => (
                <tr key={c.day}>
                  <td>Day {c.day}</td>
                  <td>{c.due_on}</td>
                  <td>
                    <span className="badge">{c.status === "upcoming" ? `opens ${c.opens_on}` : c.status}</span>
                    {c.overdue && <span className="badge"> overdue</span>}
                  </td>
                  {c.checkin ? (
                    c.checkin.still_in_role ? (
                      (["ownership", "learning"] as const).map((k) => (
                        <td key={k}>
                          {c.checkin![k].level ? (
                            <>
                              <LevelBar level={c.checkin![k].level} /> {c.checkin![k].level}
                            </>
                          ) : (
                            <span className="muted">not seen enough yet</span>
                          )}
                          {c.checkin![k].example && <div className="muted">{c.checkin![k].example}</div>}
                        </td>
                      ))
                    ) : (
                      <td colSpan={2} className="muted">
                        No longer in the role.
                      </td>
                    )
                  ) : (
                    <td colSpan={2} />
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {isAdmin &&
            outcome.checkpoints
              .filter((c) => c.status === "open")
              .map((c) => (
                <CheckinFormView key={c.day} day={c.day} form={outcome.form} onSubmit={(b) => post(`checkins/${c.day}`, b)} />
              ))}
        </>
      )}
    </div>
  );
}

function CheckinFormView({
  day,
  form,
  onSubmit,
}: {
  day: number;
  form: CheckinForm;
  onSubmit: (body: unknown) => void;
}) {
  const [inRole, setInRole] = useState(true);
  const [levels, setLevels] = useState<Record<ReadinessDimension, string>>({ ownership: "", learning: "" });
  const [examples, setExamples] = useState<Record<ReadinessDimension, string>>({ ownership: "", learning: "" });
  const ready =
    !inRole ||
    form.questions.every(
      (q) => levels[q.key] === NOT_SEEN || (levels[q.key] && examples[q.key].trim().length >= form.example_min_chars),
    );

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const rating = (k: ReadinessDimension) => ({
      level: levels[k] === NOT_SEEN ? null : Number(levels[k]),
      example: examples[k],
    });
    onSubmit(inRole ? { still_in_role: true, ownership: rating("ownership"), learning: rating("learning") } : { still_in_role: false });
  }

  return (
    <form className="panel" onSubmit={submit}>
      <h4 style={{ marginTop: 0 }}>Day {day} check-in (about 3 minutes)</h4>
      <ul className="muted">
        {form.instructions.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
      <label>
        <input type="checkbox" checked={inRole} onChange={(e) => setInRole(e.target.checked)} /> Still in the role
      </label>
      {inRole &&
        form.questions.map((q) => (
          <fieldset key={q.key}>
            <legend>
              {q.name}: {q.question}
            </legend>
            {[1, 2, 3, 4, 5].map((n) => (
              <label key={n} style={{ display: "block" }}>
                <input
                  type="radio"
                  name={`${day}-${q.key}`}
                  checked={levels[q.key] === String(n)}
                  onChange={() => setLevels({ ...levels, [q.key]: String(n) })}
                />{" "}
                <strong>{n}</strong> {q.anchors[String(n)]}
              </label>
            ))}
            <label style={{ display: "block" }}>
              <input
                type="radio"
                name={`${day}-${q.key}`}
                checked={levels[q.key] === NOT_SEEN}
                onChange={() => setLevels({ ...levels, [q.key]: NOT_SEEN })}
              />{" "}
              Not seen enough yet
            </label>
            <label>
              One concrete example from their work
              <textarea
                rows={2}
                maxLength={1500}
                value={examples[q.key]}
                onChange={(e) => setExamples({ ...examples, [q.key]: e.target.value })}
              />
            </label>
          </fieldset>
        ))}
      <p className="muted">Never asked: {form.never_ask.join("; ")}. A recorded check-in cannot be changed.</p>
      <button className="primary" disabled={!ready}>
        Record day {day} check-in
      </button>
    </form>
  );
}
