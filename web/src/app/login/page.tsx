"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, session } from "@/lib/api";
import { ErrorBox } from "@/lib/ui";

export default function Login() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<unknown>(null);

  // Operator sign-in links (scripts/login_link.py) carry the token in the fragment.
  useEffect(() => {
    const token = new URLSearchParams(window.location.hash.slice(1)).get("token");
    if (!token) return;
    window.history.replaceState(null, "", window.location.pathname);
    api<{ session_token: string }>("/auth/session", { method: "POST", body: { token }, auth: false })
      .then((s) => {
        session.set(s.session_token);
        router.replace("/");
      })
      .catch(setError);
  }, [router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await api<{ sent: boolean; dev_login_token?: string }>("/auth/magic-link", {
        method: "POST",
        body: { email },
        auth: false,
      });
      if (r.dev_login_token) {
        // Local/test only: the API returns the login token instead of emailing it.
        const s = await api<{ session_token: string }>("/auth/session", {
          method: "POST",
          body: { token: r.dev_login_token },
          auth: false,
        });
        session.set(s.session_token);
        router.replace("/");
      } else setSent(true);
    } catch (err) {
      setError(err);
    }
  }

  return (
    <div className="panel" style={{ maxWidth: 420 }}>
      <h1>Sign in</h1>
      <p className="muted">For employers and reviewers. Candidates use the link in their invitation.</p>
      {sent ? (
        <p>If that email has an account, a sign-in link is on its way.</p>
      ) : (
        <form onSubmit={submit}>
          <label htmlFor="email">Work email</label>
          <input id="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          <ErrorBox error={error} />
          <p>
            <button className="primary" type="submit">
              Continue
            </button>
          </p>
        </form>
      )}
    </div>
  );
}
