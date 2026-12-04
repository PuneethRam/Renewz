"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import { api, type AssignmentOption, DIMENSION_LABELS, DIMENSIONS, type Role, type RoleConfig } from "@/lib/api";
import { Markdown } from "@/lib/markdown";
import { ErrorBox, useMe } from "@/lib/ui";

export default function AssignmentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { me } = useMe();
  const [role, setRole] = useState<Role | null>(null);
  const [options, setOptions] = useState<AssignmentOption[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<Record<string, number[]>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const canEdit = !!me && !!role && me.orgs.some((o) => o.id === role.org_id && o.role === "employer_admin");
  const current = role?.config?.assignment;

  useEffect(() => {
    Promise.all([api<Role>(`/roles/${id}`), api<AssignmentOption[]>(`/roles/${id}/assignment-options`)])
      .then(([r, opts]) => {
        setRole(r);
        setOptions(opts);
        setOpen(r.config?.assignment?.code ?? opts[0]?.code ?? null);
        const init: Record<string, number[]> = {};
        for (const o of opts)
          init[o.code] =
            r.config?.assignment?.code === o.code
              ? r.config.assignment.followup_ordinals
              : o.followups.slice(0, o.followups_to_ask).map((f) => f.ordinal);
        setPicked(init);
      })
      .catch(setError);
  }, [id]);

  async function choose(o: AssignmentOption) {
    setBusy(true);
    setError(null);
    try {
      const cfg = await api<RoleConfig>(`/roles/${id}/assignment`, {
        method: "PUT",
        body: { code: o.code, version: o.version, followup_ordinals: picked[o.code] },
      });
      setRole((r) => (r ? { ...r, config: cfg } : r));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  if (error && !options) return <ErrorBox error={error} />;
  if (!role || !options) return <p className="muted">Loading…</p>;
  return (
    <>
      <div className="row spread">
        <h1>Assignment · {role.title}</h1>
        <div className="row">
          <Link href={`/roles/${id}`}>← Framework</Link>
          <Link href={`/roles/${id}/candidates`}>Candidates →</Link>
        </div>
      </div>
      <p className="muted">
        Assignments come from the versioned library, so every rubric is calibrated. Fit is based on how much of your
        weight sits on each assignment&apos;s primary signals.
      </p>
      {current && (
        <div className="notice">
          Selected: {current.code}@{current.version} (rubric {current.rubric_version}), follow-ups{" "}
          {current.followup_ordinals.join(", ")}.
        </div>
      )}
      <ErrorBox error={error} />
      {options.map((o) => {
        const chosen = picked[o.code] ?? [];
        return (
          <div className="panel" key={o.code}>
            <div className="row spread">
              <div>
                <strong>
                  {o.code} · {o.title}
                </strong>{" "}
                {o.recommended && <span className="badge accent">Recommended</span>}{" "}
                <span className="badge">{o.time_box_minutes} min</span>
                <p className="muted" style={{ margin: "4px 0" }}>
                  {o.rationale}
                </p>
              </div>
              <button onClick={() => setOpen(open === o.code ? null : o.code)}>
                {open === o.code ? "Hide" : "Preview"}
              </button>
            </div>
            {open === o.code && (
              <>
                <h2>Brief</h2>
                <Markdown source={o.brief_md} />
                <h2>Rubric (v{o.rubric_version})</h2>
                <table>
                  <thead>
                    <tr>
                      <th>Dimension</th>
                      <th>Level 2</th>
                      <th>Level 3</th>
                      <th>Level 5</th>
                    </tr>
                  </thead>
                  <tbody>
                    {DIMENSIONS.map((d) => (
                      <tr key={d}>
                        <td>{DIMENSION_LABELS[d]}</td>
                        <td>{o.rubric[d].L2}</td>
                        <td>{o.rubric[d].L3}</td>
                        <td>{o.rubric[d].L5}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <h2>Follow-up questions (choose {o.followups_to_ask})</h2>
                {o.followups.map((f) => (
                  <label className="inline" key={f.ordinal} style={{ display: "flex", margin: "6px 0" }}>
                    <input
                      type="checkbox"
                      disabled={!canEdit}
                      checked={chosen.includes(f.ordinal)}
                      onChange={() =>
                        setPicked({
                          ...picked,
                          [o.code]: chosen.includes(f.ordinal)
                            ? chosen.filter((x) => x !== f.ordinal)
                            : [...chosen, f.ordinal].sort((a, b) => a - b),
                        })
                      }
                    />
                    {f.text}
                  </label>
                ))}
                {canEdit && (
                  <p>
                    <button
                      className="primary"
                      disabled={busy || chosen.length !== o.followups_to_ask}
                      onClick={() => choose(o)}
                    >
                      Use {o.code}
                    </button>
                  </p>
                )}
              </>
            )}
          </div>
        );
      })}
    </>
  );
}
