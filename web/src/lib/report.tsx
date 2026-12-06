// Capability report body, shared by the employer report and the candidate's own view.
// The index is always rendered next to the full dimension profile, never on its own.
import type { Report, ReportDimension } from "./api";

export function LevelBar({ level }: { level: number | null }) {
  return (
    <span className="levels" aria-label={level ? `level ${level} of 5` : "not scored"}>
      {[1, 2, 3, 4, 5].map((n) => (
        <span key={n} className={level !== null && n <= level ? "on" : ""} />
      ))}
    </span>
  );
}

function ProfileRow({ p, weighted = false }: { p: ReportDimension; weighted?: boolean }) {
  return (
    <tr>
      <td>{p.name}</td>
      {weighted && <td>{p.weight}%</td>}
      <td>
        {p.status === "scored" ? (
          <>
            <LevelBar level={p.level} /> {p.level} · {p.level_label}
          </>
        ) : (
          <span className="muted">Insufficient evidence</span>
        )}
      </td>
      <td>
        <span className={`badge conf-${p.confidence}`}>{p.confidence}</span>
      </td>
      <td>
        <span className="badge">{p.decision}</span>
      </td>
    </tr>
  );
}

export function ReportBody({ report, audience }: { report: Report; audience: "employer" | "candidate" }) {
  return (
    <>
      {report.incomplete_evidence && (
        <div className="notice">
          <strong>Incomplete evidence.</strong> Two or more dimensions are low confidence or could not be scored.
          Treat this report as partial and verify live.
        </div>
      )}

      {report.readiness && report.readiness.length > 0 && (
        <div className="panel">
          <h3 style={{ marginTop: 0 }}>Startup readiness</h3>
          {report.readiness_note && <p className="muted">{report.readiness_note}</p>}
          <table>
            <thead>
              <tr>
                <th>Behaviour</th>
                <th>Level</th>
                <th>Confidence</th>
                <th>Review</th>
              </tr>
            </thead>
            <tbody>
              {report.readiness.map((p) => (
                <ProfileRow key={p.dimension} p={p} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="panel">
        {report.readiness && report.readiness.length > 0 && <h3 style={{ marginTop: 0 }}>Technical depth</h3>}
        <div className="row spread">
          <div>
            <div className="muted">Weighted capability index</div>
            <div className="index">{report.index ?? "—"}</div>
          </div>
          <p className="muted" style={{ maxWidth: 520, margin: 0 }}>
            {report.index_note}
            {report.index_renormalised && " Dimensions without enough evidence are left out and the weights re-normalised."}
          </p>
        </div>
        <table>
          <thead>
            <tr>
              <th>Dimension</th>
              <th>Weight</th>
              <th>Level</th>
              <th>Confidence</th>
              <th>Review</th>
            </tr>
          </thead>
          <tbody>
            {report.profile.map((p) => (
              <ProfileRow key={p.dimension} p={p} weighted />
            ))}
          </tbody>
        </table>
      </div>

      <div className="grid2">
        <div className="panel">
          <h3>Strengths in this assignment</h3>
          {report.strengths.length ? (
            <ul>{report.strengths.map((s) => <li key={s}>{s}</li>)}</ul>
          ) : (
            <p className="muted">No dimension reached level 4 in this assignment.</p>
          )}
        </div>
        <div className="panel">
          <h3>Areas to develop</h3>
          {report.development_areas.length ? (
            <ul>{report.development_areas.map((s) => <li key={s}>{s}</li>)}</ul>
          ) : (
            <p className="muted">No dimension was at level 2 or below.</p>
          )}
        </div>
      </div>

      {audience === "employer" && report.verify_live.length > 0 && (
        <div className="panel">
          <h3>Verify live</h3>
          <p className="muted">Not yet backed by high-confidence evidence. Cover these in the live session.</p>
          <ul>
            {report.verify_live.map((v) => (
              <li key={v.dimension}>
                {v.name} <span className="muted">({v.why})</span>
              </li>
            ))}
          </ul>
          {report.verification_guide && (
            <details>
              <summary>Live-session guide for {report.assignment.code}</summary>
              <dl>
                {Object.entries(report.verification_guide).map(([seg, q]) => (
                  <div key={seg}>
                    <dt>{seg}</dt>
                    <dd>{q}</dd>
                  </div>
                ))}
              </dl>
            </details>
          )}
        </div>
      )}

      <h2>Evidence by dimension</h2>
      {[...(report.readiness ?? []), ...report.profile].map((p) => (
        <details key={p.dimension} className="panel">
          <summary>
            <strong>{p.name}</strong> · {p.status === "scored" ? `level ${p.level}` : "insufficient evidence"} ·{" "}
            {p.evidence.length} evidence items
          </summary>
          {p.rationale && <p className="prose">{p.rationale}</p>}
          {p.review_reasons.length > 0 && (
            <div className="notice">
              Reviewer changed this dimension: {p.review_reasons.filter((r, i, a) => a.indexOf(r) === i).join(" · ")}
            </div>
          )}
          {p.limitations && <p className="muted">Limitations: {p.limitations}</p>}
          <ul className="evidence">
            {p.evidence.map((e) => (
              <li key={e.ref}>
                <code>{e.ref}</code> <span className="badge">{e.source}</span> <code>{e.pointer}</code>
                {e.added_by === "reviewer" && <span className="badge">added by reviewer</span>}
                {e.note && <div>{e.note}</div>}
                <pre className="excerpt">{e.excerpt}</pre>
              </li>
            ))}
          </ul>
        </details>
      ))}

      <div className="panel muted">
        <strong>How this was produced.</strong> {report.limitations.join(" ")} Every score was proposed from cited
        evidence and then approved or changed by a human reviewer. There is no automatic rejection.
        <br />
        Framework {report.versions.framework} · role config v{report.versions.role_config} · assignment{" "}
        {report.versions.assignment} · rubric {report.versions.rubric} · pipeline {report.versions.pipeline}
        {report.versions.models.length > 0 && <> · models: {report.versions.models.join(", ")}</>}
      </div>
    </>
  );
}
