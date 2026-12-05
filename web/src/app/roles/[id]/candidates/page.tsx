"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import { api, type InvitationRow, type Role } from "@/lib/api";
import { ErrorBox, useMe } from "@/lib/ui";

export default function Candidates({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { me } = useMe();
  const [role, setRole] = useState<Role | null>(null);
  const [rows, setRows] = useState<InvitationRow[] | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const canInvite = !!me && !!role && me.orgs.some((o) => o.id === role.org_id && o.role === "employer_admin");

  const load = useCallback(() => {
    Promise.all([api<Role>(`/roles/${id}`), api<InvitationRow[]>(`/roles/${id}/invitations`)])
      .then(([r, inv]) => {
        setRole(r);
        setRows(inv);
      })
      .catch(setError);
  }, [id]);
  useEffect(load, [load]);

  async function invite(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await api<{ link: string }>(`/roles/${id}/invitations`, {
        method: "POST",
        body: { display_name: name, email },
      });
      setLink(r.link);
      setName("");
      setEmail("");
      load();
    } catch (err) {
      setError(err);
    }
  }

  if (error && !rows) return <ErrorBox error={error} />;
  if (!role || !rows) return <p className="muted">Loading…</p>;
  const cfg = role.config;
  return (
    <>
      <div className="row spread">
        <h1>Candidates · {role.title}</h1>
        <div className="row">
          <Link href={`/roles/${id}`}>← Framework</Link>
          <Link href={`/roles/${id}/assignment`}>← Assignment</Link>
          <Link href={`/roles/${id}/compare`}>Compare →</Link>
        </div>
      </div>
      {canInvite && (
        <form className="panel" onSubmit={invite}>
          <h2 style={{ marginTop: 0 }}>Invite a candidate</h2>
          {!cfg?.assignment && <div className="notice">Choose an assignment before inviting candidates.</div>}
          {cfg?.status === "draft" && cfg.assignment && (
            <div className="notice">
              Inviting locks framework v{cfg.version}. Later edits create a new version; this candidate keeps v
              {cfg.version}.
            </div>
          )}
          <div className="row">
            <input type="text" placeholder="Name" required value={name} onChange={(e) => setName(e.target.value)} style={{ flex: 1 }} />
            <input type="email" placeholder="Email" required value={email} onChange={(e) => setEmail(e.target.value)} style={{ flex: 1 }} />
            <button className="primary" type="submit" disabled={!cfg?.assignment}>
              Create link
            </button>
          </div>
          {link && (
            <p>
              Send this link to the candidate. It is shown only once: <code className="link">{link}</code>
            </p>
          )}
        </form>
      )}
      <ErrorBox error={error} />
      <h2>Invitations</h2>
      <p className="muted">Workflow status only, in invitation order. Nothing here ranks or filters candidates.</p>
      {rows.length === 0 ? (
        <p className="muted">No invitations yet.</p>
      ) : (
        <table className="panel">
          <thead>
            <tr>
              <th>Candidate</th>
              <th>Status</th>
              <th>Evaluation</th>
              <th>Assignment</th>
              <th>Framework</th>
              <th>Invited</th>
              <th>Expires</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>
                  {r.candidate_name}
                  <br />
                  <span className="muted">{r.candidate_email}</span>
                </td>
                <td>
                  <span className="badge">{r.status}</span>
                </td>
                <td>
                  {r.evaluation ? (
                    <>
                      <span className="badge">{r.evaluation.status}</span>
                      {["proposed", "in_review"].includes(r.evaluation.status) && (
                        <>
                          {" "}
                          <Link href={`/review/${r.evaluation.id}`}>Review</Link>
                        </>
                      )}
                      {["approved", "released"].includes(r.evaluation.status) && (
                        <>
                          {" "}
                          <Link href={`/reports/${r.evaluation.id}`}>Report</Link>
                        </>
                      )}
                      {r.evaluation.status_detail && (
                        <>
                          <br />
                          <span className="muted">{r.evaluation.status_detail}</span>
                        </>
                      )}
                    </>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
                <td>{r.assignment}</td>
                <td>v{r.config_version}</td>
                <td>{new Date(r.invited_at).toLocaleDateString()}</td>
                <td>{new Date(r.expires_at).toLocaleDateString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
