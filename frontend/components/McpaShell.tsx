"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useEffect, useState } from "react";
import {
  User,
  createUserWithEmailAndPassword,
  onAuthStateChanged,
  sendEmailVerification,
  signInWithEmailAndPassword,
  signOut,
} from "firebase/auth";
import { mcpaAuth } from "@/lib/authedApi";
import AppNav from "@/components/AppNav";
import { type Lang, useLanguage } from "@/components/LanguageProvider";
import "./mcpa-review.css";

export type { Lang };

export function EmergencyNotice({ lang }: { lang: Lang }) {
  return (
    <p className="mr-emergency" role="alert">
      {lang === "ha"
        ? "Idan wannan na iya zama gaggawa (misali wahalar numfashi, ciwon ƙirji, zubar jini mai yawa ko suma), ka je asibiti mafi kusa ko ka kira sabis ɗin gaggawa na yankinku yanzu. Kada ka jira mai dubawa. M-CPA bai tuntuɓi kowa ba, kuma bai tura ka ko'ina ba."
        : "If this may be an emergency (for example difficulty breathing, chest pain, heavy bleeding or loss of consciousness), go to the nearest hospital or call your local emergency service now. Do not wait for a reviewer. M-CPA has not contacted anyone or made a referral."}
    </p>
  );
}

export default function McpaShell({
  title,
  allowRegistration = true,
  signInNote,
  children,
}: {
  title: { en: string; ha: string };
  allowRegistration?: boolean;
  signInNote?: { en: string; ha: string };
  children: (lang: Lang) => ReactNode;
}) {
  const { lang, setLang } = useLanguage();
  const [menuOpen, setMenuOpen] = useState(false);
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [verified, setVerified] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState<"" | "sent" | "failed">("");
  const t = (en: string, ha: string) => (lang === "ha" ? ha : en);

  useEffect(
    () =>
      onAuthStateChanged(mcpaAuth(), (next) => {
        setUser(next);
        setVerified(Boolean(next?.emailVerified));
      }),
    []
  );

  async function attempt(action: () => Promise<unknown>, success: "" | "sent" = "") {
    setNotice("");
    try {
      await action();
      setNotice(success);
    } catch {
      setNotice("failed");
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    attempt(() => signInWithEmailAndPassword(mcpaAuth(), email, password));
  }

  return (
    <main className="mr-shell">
      <header className="mr-header">
        <Link href="/">M-CPA</Link>
        <h1>{title[lang]}</h1>
        <div>
          <button type="button" aria-pressed={lang === "en"} onClick={() => setLang("en")}>EN</button>
          <button type="button" aria-pressed={lang === "ha"} onClick={() => setLang("ha")}>HA</button>
          {user && (
            <button type="button" onClick={() => signOut(mcpaAuth())}>
              {t("Sign out", "Fita")}
            </button>
          )}
        </div>
      </header>

      <div className={menuOpen ? "mcpa-topnav is-open" : "mcpa-topnav"}
        onKeyDown={(e) => { if (e.key === "Escape") setMenuOpen(false); }}>
        <button type="button" className="mcpa-nav-toggle" aria-expanded={menuOpen}
          onClick={() => setMenuOpen((open) => !open)}>
          {t("Menu", "Menu")}
        </button>
        <AppNav onNavigate={() => setMenuOpen(false)} />
      </div>

      <div className="mr-body" lang={lang}>
        {user === undefined && <p>{t("Loading...", "Ana lodawa...")}</p>}

        {user === null && (
          <form className="mr-card" onSubmit={submit}>
            {signInNote && <p>{signInNote[lang]}</p>}
            <label>
              {t("Email", "Imel")}
              <input type="email" autoComplete="email" required value={email}
                onChange={(e) => setEmail(e.target.value)} />
            </label>
            <label>
              {t("Password", "Kalmar sirri")}
              <input type="password" autoComplete="current-password" required minLength={6}
                value={password} onChange={(e) => setPassword(e.target.value)} />
            </label>
            <button type="submit">{t("Sign in", "Shiga")}</button>
            {allowRegistration && (
              <button type="button" onClick={() => attempt(async () => {
                const created = await createUserWithEmailAndPassword(mcpaAuth(), email, password);
                await sendEmailVerification(created.user);
              }, "sent")}>
                {t("Create account", "Buɗe asusu")}
              </button>
            )}
          </form>
        )}

        {user && !verified && (
          <div className="mr-card">
            <p>{t("Verify your email to continue.", "Tabbatar da imel ɗinka don ci gaba.")}</p>
            <button type="button" onClick={() => attempt(() => sendEmailVerification(user), "sent")}>
              {t("Send verification email", "Aika imel na tabbatarwa")}
            </button>
            <button type="button" onClick={() => attempt(async () => {
              await user.reload();
              await user.getIdToken(true);
              setVerified(user.emailVerified);
            })}>
              {t("I have verified", "Na tabbatar")}
            </button>
          </div>
        )}

        {notice && (
          <p role="status">
            {notice === "sent"
              ? t("Verification email sent.", "An aika imel na tabbatarwa.")
              : t("That did not work. Check your details and try again.",
                  "Bai yi aiki ba. Duba bayananka ka sake gwadawa.")}
          </p>
        )}
        {user && verified ? <div key={user.uid}>{children(lang)}</div>
          : <EmergencyNotice lang={lang} />}
      </div>
    </main>
  );
}
