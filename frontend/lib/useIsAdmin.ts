"use client";

import { useEffect, useState } from "react";

// UX only: decides whether to SHOW the admin link. The backend authorizes every
// admin request. Starts false and stays false on any doubt or failure.
export function useIsAdmin() {
  const [isAdmin, setIsAdmin] = useState(false);

  useEffect(() => {
    let active = true;
    let check = 0;
    let unsubscribe: (() => void) | undefined;

    async function start() {
      // Loaded on demand, so a Firebase problem cannot break public Ask M-CPA.
      const [{ api, mcpaAuth }, { onIdTokenChanged }] = await Promise.all([
        import("@/lib/authedApi"),
        import("firebase/auth"),
      ]);
      if (!active) return;

      unsubscribe = onIdTokenChanged(mcpaAuth(), async (user) => {
        const current = ++check;
        setIsAdmin(false);
        if (!user || user.isAnonymous) return;
        try {
          const result = await api<{ admin?: unknown }>("/api/v1/admin/me");
          if (active && current === check) setIsAdmin(result.admin === true);
        } catch {
          // 401, 403, 503 and network errors all leave the link hidden.
        }
      });
    }

    start().catch(() => {});

    return () => {
      active = false;
      unsubscribe?.();
    };
  }, []);

  return isAdmin;
}
