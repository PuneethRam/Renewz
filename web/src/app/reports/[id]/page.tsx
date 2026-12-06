"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import { api, type Report } from "@/lib/api";
import { ReportBody } from "@/lib/report";
import { ErrorBox, useMe } from "@/lib/ui";
import { AfterHirePanel } from "./after-hire";

export default function ReportPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { me } = useMe();
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(() => {
    api<Report>(`/reports/${id}`).then(setReport).catch(setError);
  }, [id]);
  useEffect(load, [load]);

  async function release() {
    setError(null);
    try {
      await api(`/evaluations/${id}/release`, { method: "POST" });
      load();
    } catch (e) {
      setError(e);
    }
  }

  if (error && !report) return <ErrorBox error={error} />;
  if (!report) return <p className="muted">Loading…</p>;
  const isAdmin = !!me?.orgs.some((o) => o.role === "employer_admin");
  return (
    <>
      <div className="row spread">
        <div>
          <h1>Capability report · {report.candidate?.name ?? "candidate"}</h1>
          <p className="muted">
            {report.role.title} · {report.assignment.code} {report.assignment.title}{" "}
            <span className="badge">{report.status}</span>
            {report.released_at && <> · released {new Date(report.released_at).toLocaleDateString()}</>}
          </p>
        </div>
        <div className="row">
          <Link href={`/roles/${report.role.id}/candidates`}>← Candidates</Link>
          <Link href={`/roles/${report.role.id}/compare`}>Compare</Link>
          <Link href={`/review/${report.evaluation_id}`}>Review record</Link>
        </div>
      </div>
      <ErrorBox error={error} />
      {report.status === "approved" && (
        <div className="notice row spread">
          <span>Preview. Approved by the reviewer but not yet released to the employer team or the candidate.</span>
          {isAdmin && (
            <button className="primary" onClick={release}>
              Release report
            </button>
          )}
        </div>
      )}
      <ReportBody report={report} audience="employer" />
      {report.status === "released" && <AfterHirePanel evaluationId={report.evaluation_id} isAdmin={isAdmin} />}
      {report.flags && report.flags.length > 0 && (
        <div className="panel">
          <h3>Flags raised</h3>
          <ul>
            {report.flags.map((f, i) => (
              <li key={i}>
                <span className="badge">{f.kind}</span> {f.detail}
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
