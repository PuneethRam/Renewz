"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Role, session } from "@/lib/api";
import { ErrorBox, useMe } from "@/lib/ui";

export default function Home() {
  const { me, error } = useMe();
  const [roles, setRoles] = useState<Role[] | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const org = me?.orgs[0];

  useEffect(() => {
    if (org) api<Role[]>(`/roles?org_id=${org.id}`).then(setRoles).catch(setLoadError);
  }, [org]);

  if (error) return <ErrorBox error={error} />;
  if (!me) return <p className="muted">Loading…</p>;
  if (!org) return <p>You are not a member of any organisation yet.</p>;
  return (
    <>
      <div className="row spread">
        <div>
          <h1>Roles</h1>
          <p className="muted">
            {org.name} · signed in as {me.email} ({org.role.replace("_", " ")})
          </p>
        </div>
        <div className="row">
          {org.role !== "employer_viewer" && (
            <Link href="/review">
              <button>Review queue</button>
            </Link>
          )}
          {org.role === "employer_admin" && (
            <Link href="/roles/new">
              <button className="primary">New role from JD</button>
            </Link>
          )}
          <button
            onClick={() => {
              session.clear();
              window.location.href = "/login";
            }}
          >
            Sign out
          </button>
        </div>
      </div>
      <ErrorBox error={loadError} />
      {roles?.length === 0 && <p className="muted">No roles yet.</p>}
      {roles?.map((r) => (
        <div key={r.id} className="panel row spread">
          <div>
            <strong>{r.title}</strong>{" "}
            <span className="badge">{r.role_key.replaceAll("_", " ")}</span>
          </div>
          <div className="row">
            <Link href={`/roles/${r.id}`}>Framework</Link>
            <Link href={`/roles/${r.id}/assignment`}>Assignment</Link>
            <Link href={`/roles/${r.id}/candidates`}>Candidates</Link>
            <Link href={`/roles/${r.id}/compare`}>Compare</Link>
          </div>
        </div>
      ))}
    </>
  );
}
