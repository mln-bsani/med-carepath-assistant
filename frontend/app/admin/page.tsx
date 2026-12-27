"use client";

import { useCallback, useEffect, useState } from "react";
import McpaShell, { Lang } from "@/components/McpaShell";
import { api } from "@/lib/authedApi";
import { ApiError } from "@/lib/bearer";
import "./admin.css";

type Access = "checking" | "allowed" | "signin" | "denied" | "unavailable" | "failed";

const MESSAGES: Record<Exclude<Access, "allowed">, { en: string; ha: string }> = {
  checking: { en: "Checking admin access...", ha: "Ana duba izinin gudanarwa..." },
  signin: {
    en: "Your sign-in could not be confirmed. Sign out, then sign in again.",
    ha: "Ba a iya tabbatar da shigarka ba. Fita, sannan ka sake shiga.",
  },
  denied: {
    en: "Access denied. This account does not have admin access.",
    ha: "An hana shiga. Wannan asusun ba shi da izinin gudanarwa.",
  },
  unavailable: {
    en: "Admin access cannot be checked right now. Try again later.",
    ha: "Ba za a iya duba izinin gudanarwa yanzu ba. Ka sake gwadawa daga baya.",
  },
  failed: {
    en: "Could not reach the service. Check your connection and try again.",
    ha: "Ba a iya kaiwa ga sabis ɗin ba. Duba haɗin intanet ka sake gwadawa.",
  },
};

// Planned areas. None has a backend API yet, so none shows data or controls.
const SECTIONS = [
  { en: "Overview", ha: "Taƙaitawa" },
  { en: "Case monitoring", ha: "Sa ido kan tambayoyi" },
  { en: "Reviewer management", ha: "Gudanar da masu dubawa" },
  { en: "Audit and system activity", ha: "Tarihin ayyuka da tsarin" },
  { en: "Facilities and services", ha: "Cibiyoyi da ayyuka" },
];

function Dashboard({ lang }: { lang: Lang }) {
  const [access, setAccess] = useState<Access>("checking");

  const checkAccess = useCallback(async () => {
    setAccess("checking");
    try {
      const result = await api<{ admin?: unknown }>("/api/v1/admin/me");
      setAccess(result.admin === true ? "allowed" : "denied");
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 0;
      setAccess(
        status === 401 ? "signin"
          : status === 403 ? "denied"
            : status === 503 ? "unavailable"
              : "failed"
      );
    }
  }, []);

  useEffect(() => {
    checkAccess();
  }, [checkAccess]);

  if (access !== "allowed") {
    return (
      <div className="mr-card">
        <p role={access === "checking" ? "status" : "alert"}>{MESSAGES[access][lang]}</p>
        {access !== "checking" && (
          <button type="button" onClick={() => checkAccess()}>
            {lang === "ha" ? "Sake gwadawa" : "Try again"}
          </button>
        )}
      </div>
    );
  }

  return (
    <section aria-labelledby="ad-heading">
      <h2 id="ad-heading">{lang === "ha" ? "Allon gudanarwa" : "Admin dashboard"}</h2>
      <ul className="ad-grid">
        {SECTIONS.map((section) => (
          <li key={section.en} className="mr-card">
            <h3>{section[lang]}</h3>
            <span className="ad-state">{lang === "ha" ? "Ba a haɗa shi ba tukuna" : "Not connected yet"}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function AdminPage() {
  return (
    <McpaShell
      title={{ en: "Admin Portal", ha: "Shafin gudanarwa" }}
      allowRegistration={false}
      signInNote={{
        en: "Sign in with an authorised administrator account. Admin accounts cannot be created here.",
        ha: "Shiga da asusun mai gudanarwa mai izini. Ba za a iya buɗe asusun gudanarwa a nan ba.",
      }}
    >
      {(lang) => <Dashboard lang={lang} />}
    </McpaShell>
  );
}
