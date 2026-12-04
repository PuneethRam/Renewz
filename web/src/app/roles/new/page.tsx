"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, type Role } from "@/lib/api";
import { ErrorBox, useMe } from "@/lib/ui";

export default function NewRole() {
  const router = useRouter();
  const { me, error: meError } = useMe();
  const [title, setTitle] = useState("");
  const [roleKey, setRoleKey] = useState<Role["role_key"]>("ai_product_engineer");
  const [jd, setJd] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const org = me?.orgs.find((o) => o.role === "employer_admin");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!org) return;
    setBusy(true);
    setError(null);
    try {
      const role = await api<Role>("/roles", {
        method: "POST",
        body: { org_id: org.id, title, role_key: roleKey, jd_text: jd },
      });
      await api(`/roles/${role.id}/draft-framework`, { method: "POST" });
      router.push(`/roles/${role.id}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  if (meError) return <ErrorBox error={meError} />;
  if (me && !org) return <p>Only employer admins can create roles.</p>;
  return (
    <form onSubmit={submit}>
      <h1>New role</h1>
      <p className="muted">
        Paste the job description. The AI drafts a capability framework (responsibilities mapped to six
        dimensions, with weights) that you then edit. Only the JD is sent to the model.
      </p>
      <label htmlFor="title">Role title</label>
      <input id="title" type="text" required value={title} onChange={(e) => setTitle(e.target.value)} />
      <label htmlFor="rolekey">Role family</label>
      <select id="rolekey" value={roleKey} onChange={(e) => setRoleKey(e.target.value as Role["role_key"])}>
        <option value="ai_product_engineer">AI-native Product Engineer</option>
        <option value="full_stack_engineer">Full-Stack Engineer</option>
      </select>
      <label htmlFor="jd">Job description</label>
      <textarea id="jd" required minLength={50} rows={14} value={jd} onChange={(e) => setJd(e.target.value)} />
      <ErrorBox error={error} />
      <p>
        <button className="primary" type="submit" disabled={busy || !org}>
          {busy ? "Drafting framework…" : "Draft framework"}
        </button>
      </p>
    </form>
  );
}
