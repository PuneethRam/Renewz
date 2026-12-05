"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type QueueRow } from "@/lib/api";
import { ErrorBox, useMe } from "@/lib/ui";

export default function ReviewQueue() {
  const { me, error } = useMe();
  const [rows, setRows] = useState<QueueRow[] | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const org = me?.orgs.find((o) => o.role === "reviewer" || o.role === "employer_admin");

  useEffect(() => {
    if (org) api<QueueRow[]>(`/review/queue?org_id=${org.id}`).then(setRows).catch(setLoadError);
  }, [org]);

  if (error) return <ErrorBox error={error} />;
  if (!me) return <p className="muted">Loading…</p>;
  if (!org) return <p>Only reviewers and employer admins can review evaluations.</p>;
  return (
    <>
      <div className="row spread">
        <h1>Review queue</h1>
        <Link href="/">← Roles</Link>
      </div>
      <p className="muted">
        Oldest submission first. Candidates stay anonymous until every dimension is decided and you approve.
      </p>
      <ErrorBox error={loadError} />
      {rows?.length === 0 && <p className="muted">Nothing is waiting for review.</p>}
      {rows && rows.length > 0 && (
        <table className="panel">
          <thead>
            <tr>
              <th>Submission</th>
              <th>Role</th>
              <th>Assignment</th>
              <th>Status</th>
              <th>Decided</th>
              <th>Flags</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.evaluation_id}>
                <td>
                  <Link href={`/review/${r.evaluation_id}`}>{new Date(r.submitted_at).toLocaleString()}</Link>
                </td>
                <td>{r.role_title}</td>
                <td>{r.assignment}</td>
                <td>
                  <span className="badge">{r.status}</span>
                </td>
                <td>{r.decided_dimensions}/6</td>
                <td>{r.flags.length ? r.flags.map((f) => <span key={f} className="badge">{f}</span>) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
