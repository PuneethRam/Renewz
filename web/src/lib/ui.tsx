"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ApiError, api, type Me, session } from "./api";

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const text = error instanceof Error ? error.message : String(error);
  return <div className="error" role="alert">{text}</div>;
}

/** Loads the signed-in user, redirecting to /login when there is no valid session. */
export function useMe(): { me: Me | null; error: unknown } {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    if (!session.get()) {
      router.replace("/login");
      return;
    }
    api<Me>("/me")
      .then(setMe)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) {
          session.clear();
          router.replace("/login");
        } else setError(e);
      });
  }, [router]);
  return { me, error };
}
