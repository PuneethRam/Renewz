"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import {
  api,
  DIMENSION_LABELS,
  DIMENSIONS,
  type Dimension,
  type Responsibility,
  type Role,
  type RoleConfig,
} from "@/lib/api";
import { ErrorBox, useMe } from "@/lib/ui";

const MIN = 5;
const MAX = 35;
const MAX_SUBFOCUS = 3;

export default function RoleFramework({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { me } = useMe();
  const [role, setRole] = useState<Role | null>(null);
  const [cfg, setCfg] = useState<RoleConfig | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const canEdit = !!me && !!role && me.orgs.some((o) => o.id === role.org_id && o.role === "employer_admin");

  useEffect(() => {
    api<Role>(`/roles/${id}`)
      .then((r) => {
        setRole(r);
        setCfg(r.config ?? null);
      })
      .catch(setError);
  }, [id]);

  if (error && !role) return <ErrorBox error={error} />;
  if (!role) return <p className="muted">Loading…</p>;

  const total = cfg ? DIMENSIONS.reduce((s, d) => s + cfg.weights[d], 0) : 0;

  function update(patch: Partial<RoleConfig>) {
    setCfg((c) => (c ? { ...c, ...patch } : c));
    setSaved(null);
  }

  async function run(fn: () => Promise<RoleConfig>, message: string) {
    setBusy(true);
    setError(null);
    try {
      setCfg(await fn());
      setSaved(message);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(
      () =>
        api<RoleConfig>(`/roles/${id}/config`, {
          method: "PUT",
          body: {
            weights: cfg!.weights,
            subfocus: Object.fromEntries(
              Object.entries(cfg!.subfocus).map(([d, notes]) => [d, (notes ?? []).map((n) => n.trim()).filter(Boolean)]),
            ),
            responsibility_map: cfg!.responsibility_map,
          },
        }),
      "Saved.",
    );
  const redraft = () =>
    run(async () => {
      const r = await api<{ config: RoleConfig; llm_failed: boolean }>(`/roles/${id}/draft-framework`, {
        method: "POST",
      });
      if (r.llm_failed) throw new Error("The AI draft failed; the current weights were kept. Edit them by hand.");
      return r.config;
    }, "New AI draft loaded.");

  return (
    <>
      <div className="row spread">
        <div>
          <h1>{role.title}</h1>
          <p className="muted">Framework {cfg?.framework_version ?? "–"} · configuration v{cfg?.version ?? "–"}</p>
        </div>
        <div className="row">
          <Link href={`/roles/${id}/assignment`}>Assignment →</Link>
          <Link href={`/roles/${id}/candidates`}>Candidates →</Link>
        </div>
      </div>

      {!cfg && (
        <div className="panel">
          <p>No framework yet.</p>
          {canEdit && <button className="primary" onClick={redraft} disabled={busy}>Draft with AI</button>}
        </div>
      )}

      {cfg && (
        <>
          {cfg.status === "locked" && (
            <div className="notice">
              v{cfg.version} is locked because candidates have been invited under it. Saving creates
              v{cfg.version + 1}; invited candidates keep v{cfg.version}.
            </div>
          )}
          {cfg.draft_source && (
            <p className="muted">
              Drafted by {cfg.draft_source.provider}/{cfg.draft_source.model} with prompt {cfg.draft_source.prompt}.
              Review every line before inviting candidates.
            </p>
          )}

          <h2>Weights</h2>
          <div className="panel">
            <p className="muted">Each dimension {MIN}–{MAX}%, total 100%.</p>
            {DIMENSIONS.map((d) => (
              <div className="weight" key={d}>
                <span>{DIMENSION_LABELS[d]}</span>
                <input
                  type="range"
                  min={MIN}
                  max={MAX}
                  value={cfg.weights[d]}
                  disabled={!canEdit}
                  aria-label={`${DIMENSION_LABELS[d]} weight`}
                  onChange={(e) => update({ weights: { ...cfg.weights, [d]: Number(e.target.value) } })}
                />
                <strong>{cfg.weights[d]}%</strong>
              </div>
            ))}
            <p className={total === 100 ? "muted" : "error"}>Total: {total}%</p>
          </div>

          <h2>Responsibilities → dimensions</h2>
          <div className="panel">
            {cfg.responsibility_map.map((r, i) => (
              <ResponsibilityRow
                key={i}
                value={r}
                disabled={!canEdit}
                onChange={(v) =>
                  update({ responsibility_map: cfg.responsibility_map.map((x, j) => (j === i ? v : x)) })
                }
                onRemove={() => update({ responsibility_map: cfg.responsibility_map.filter((_, j) => j !== i) })}
              />
            ))}
            {canEdit && (
              <button
                onClick={() =>
                  update({
                    responsibility_map: [...cfg.responsibility_map, { responsibility: "", dimensions: ["execution"] }],
                  })
                }
              >
                Add responsibility
              </button>
            )}
          </div>

          <h2>Subfocus notes</h2>
          <div className="panel">
            <p className="muted">Up to {MAX_SUBFOCUS} short notes per dimension, one per line.</p>
            {DIMENSIONS.map((d) => (
              <div key={d}>
                <label htmlFor={`sf-${d}`}>{DIMENSION_LABELS[d]}</label>
                <textarea
                  id={`sf-${d}`}
                  rows={2}
                  style={{ minHeight: 0 }}
                  disabled={!canEdit}
                  value={(cfg.subfocus[d] ?? []).join("\n")}
                  onChange={(e) =>
                    update({
                      subfocus: {
                        ...cfg.subfocus,
                        [d]: e.target.value.split("\n").filter((x, i, all) => x.trim() || i === all.length - 1),
                      },
                    })
                  }
                />
              </div>
            ))}
          </div>

          <ErrorBox error={error} />
          {saved && <p className="muted">{saved}</p>}
          {canEdit && (
            <div className="row">
              <button onClick={redraft} disabled={busy}>
                Re-draft with AI
              </button>
              <button className="primary" onClick={save} disabled={busy || total !== 100}>
                Save framework
              </button>
            </div>
          )}
        </>
      )}
    </>
  );
}

function ResponsibilityRow({
  value,
  disabled,
  onChange,
  onRemove,
}: {
  value: Responsibility;
  disabled: boolean;
  onChange: (v: Responsibility) => void;
  onRemove: () => void;
}) {
  function toggle(d: Dimension) {
    const has = value.dimensions.includes(d);
    if (!has && value.dimensions.length >= 3) return;
    const dims = has ? value.dimensions.filter((x) => x !== d) : [...value.dimensions, d];
    if (dims.length) onChange({ ...value, dimensions: dims });
  }
  return (
    <div style={{ borderBottom: "1px solid var(--line)", padding: "8px 0" }}>
      <div className="row">
        <input
          type="text"
          value={value.responsibility}
          disabled={disabled}
          maxLength={300}
          aria-label="Responsibility"
          onChange={(e) => onChange({ ...value, responsibility: e.target.value })}
          style={{ flex: 1 }}
        />
        {!disabled && <button onClick={onRemove}>Remove</button>}
      </div>
      <div style={{ marginTop: 6 }}>
        {DIMENSIONS.map((d) => (
          <label className="inline" key={d}>
            <input
              type="checkbox"
              checked={value.dimensions.includes(d)}
              disabled={disabled}
              onChange={() => toggle(d)}
            />
            {DIMENSION_LABELS[d]}
          </label>
        ))}
      </div>
    </div>
  );
}
