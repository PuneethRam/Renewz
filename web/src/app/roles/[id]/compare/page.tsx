"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import { api, type CompareResult, DIMENSION_LABELS } from "@/lib/api";
import { LevelBar } from "@/lib/report";
import { ErrorBox, useMe } from "@/lib/ui";

type Released = { evaluation_id: string; candidate: { name: string } | null };

export default function Compare({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  useMe();
  const [released, setReleased] = useState<Released[] | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [result, setResult] = useState<CompareResult | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    api<Released[]>(`/roles/${id}/released`).then(setReleased).catch(setError);
  }, [id]);

  useEffect(() => {
    if (picked.length < 2) {
      setResult(null);
      return;
    }
    api<CompareResult>(`/roles/${id}/compare?evaluation_ids=${picked.join(",")}`).then(setResult).catch(setError);
  }, [id, picked]);

  const toggle = (eid: string) =>
    setPicked((p) => (p.includes(eid) ? p.filter((x) => x !== eid) : p.length < 6 ? [...p, eid] : p));

  if (error && !released) return <ErrorBox error={error} />;
  if (!released) return <p className="muted">Loading…</p>;
  return (
    <>
      <div className="row spread">
        <h1>Compare profiles</h1>
        <Link href={`/roles/${id}/candidates`}>← Candidates</Link>
      </div>
      <p className="muted">
        Pick 2–6 released reports. Columns appear in the order you pick them. Nothing is sorted or ranked by score.
      </p>
      <ErrorBox error={error} />
      {released.length < 2 && <p className="muted">At least two released reports are needed to compare.</p>}
      <div className="panel">
        {released.map((r) => (
          <label key={r.evaluation_id} className="inline">
            <input type="checkbox" checked={picked.includes(r.evaluation_id)} onChange={() => toggle(r.evaluation_id)} />
            {r.candidate?.name ?? r.evaluation_id.slice(0, 8)}
            {picked.includes(r.evaluation_id) && <span className="badge">{picked.indexOf(r.evaluation_id) + 1}</span>}
          </label>
        ))}
      </div>
      {result && (
        <table className="panel">
          <thead>
            <tr>
              <th>Dimension</th>
              {result.columns.map((c) => (
                <th key={c.evaluation_id}>
                  <Link href={`/reports/${c.evaluation_id}`}>{c.candidate?.name}</Link>
                  {c.incomplete_evidence && (
                    <>
                      <br />
                      <span className="badge">incomplete evidence</span>
                    </>
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.dimensions.map((d) => (
              <tr key={d}>
                <td>{DIMENSION_LABELS[d]}</td>
                {result.columns.map((c) => {
                  const s = c.dimensions[d];
                  // Readiness is never weighted, so it has no weight to show.
                  const weight = d in c.weights ? c.weights[d as keyof typeof c.weights] : null;
                  return (
                    <td key={c.evaluation_id}>
                      {!s ? (
                        <span className="muted">not assessed</span>
                      ) : s.status === "scored" ? (
                        <>
                          <LevelBar level={s.level} /> {s.level}{" "}
                          <span className={`badge conf-${s.confidence}`}>{s.confidence}</span>
                        </>
                      ) : (
                        <span className="muted">insufficient evidence</span>
                      )}
                      {weight !== null && <div className="muted">weight {weight}%</div>}
                    </td>
                  );
                })}
              </tr>
            ))}
            <tr>
              <td>
                Weighted index
                <div className="muted">{result.index_note}</div>
              </td>
              {result.columns.map((c) => (
                <td key={c.evaluation_id}>
                  <strong>{c.index ?? "—"}</strong>
                  <div className="muted">config v{c.role_config}</div>
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      )}
    </>
  );
}
