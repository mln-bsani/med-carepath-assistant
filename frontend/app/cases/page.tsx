"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import McpaShell, { EmergencyNotice, Lang } from "@/components/McpaShell";
import { API_BASE_URL, api } from "@/lib/authedApi";

type ConsentNotice = {
  accepting_cases: boolean;
  version: string | null;
  retention_days: number | null;
  wording: { en: string; ha: string } | null;
};

type Case = { case_id: string; status: string; emergency_flag: boolean; created_at: string };
type Followup = {
  status: string;
  emergency_flag: boolean;
  consent_withdrawn_at: string | null;
  responses: { id: string; source: string; action: string; response_text: string | null; created_at: string }[];
};

function Cases({ lang }: { lang: Lang }) {
  const t = (en: string, ha: string) => (lang === "ha" ? ha : en);
  const STATUS_LABELS: Record<string, [string, string]> = {
    submitted: ["Submitted", "An aika"],
    under_review: ["Under review", "Ana dubawa"],
    awaiting_patient_info: ["Awaiting your information", "Ana jiran ƙarin bayaninka"],
    referral_provided: ["Referral guidance provided (no referral sent)", "An bayar da jagorar zuwa cibiyar lafiya (ba a tura referral ba)"],
    closed: ["Closed", "An rufe"],
    closed_no_review: ["Closed without review", "An rufe ba tare da dubawa ba"],
  };
  const statusLabel = (status: string) =>
    STATUS_LABELS[status]?.[lang === "ha" ? 1 : 0] ?? status.replaceAll("_", " ");
  const [cases, setCases] = useState<Case[]>([]);
  const [open, setOpen] = useState<{ id: string; data: Followup } | null>(null);
  const [question, setQuestion] = useState("");
  const [consent, setConsent] = useState(false);
  const [consentNotice, setConsentNotice] = useState<ConsentNotice | null>(null);
  const [canSubmit, setCanSubmit] = useState(false);
  const [patientReply, setPatientReply] = useState("");
  const followupRequestId = useRef("");
  const [emergency, setEmergency] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  }, []);

  const load = useCallback(async () => setCases(await api<Case[]>("/api/v1/cases")), []);

  useEffect(() => {
    run(load);
    fetch(API_BASE_URL + "/api/v1/case-consent", { cache: "no-store" })
      .then((r) => {
        if (!r.ok) throw new Error("Consent notice unavailable.");
        return r.json() as Promise<ConsentNotice>;
      })
      .then((n) => {
        setConsentNotice(n);
        setCanSubmit(
          n.accepting_cases === true &&
          typeof n.version === "string" &&
          typeof n.retention_days === "number" &&
          typeof n.wording?.en === "string" &&
          typeof n.wording?.ha === "string"
        );
      })
      .catch(() => { setConsentNotice(null); setCanSubmit(false); });
  }, [load, run]);

  const view = async (id: string) =>
    setOpen({ id, data: await api<Followup>(`/api/v1/cases/${id}/review`) });

  function submit(event: FormEvent) {
    event.preventDefault();
    run(async () => {
      const created = await api<Case>("/api/v1/cases", {
        method: "POST",
        body: { question, language: lang, trigger: "user_requested", consent, consent_version: consentNotice?.version },
      });
      setEmergency(created.emergency_flag);
      setQuestion("");
      setConsent(false);
      await load();
    });
  }

  return (
    <>
      <EmergencyNotice lang={lang} />
      {emergency && (
        <p className="mr-emergency" role="alert">
          {t("Your question may describe an emergency. Get emergency care now.",
            "Tambayarka na iya nuna gaggawa. Ka nemi taimakon gaggawa yanzu.")}
        </p>
      )}
      {error && <p role="alert">{error}</p>}

      <form className="mr-card" onSubmit={submit}>
        <label>
          {t("Question for a human reviewer", "Tambaya ga mai dubawa")}
          <textarea rows={4} maxLength={500} required value={question}
            onChange={(e) => setQuestion(e.target.value)} />
        </label>
        <p className="mr-text">
          {t(
            "For privacy, do not include names, phone numbers, addresses, hospital numbers, or other direct identifiers.",
            "Don kariya, kada ka saka sunaye, lambobin waya, adireshi, lambobin asibiti ko wasu bayanan da za su iya gane mutum."
          )}
        </p>
        <label>
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />{" "}
          {consentNotice?.wording?.[lang] ?? t("Consent notice is unavailable.", "Ba a samu sanarwar amincewa ba.")}
        </label>
        <button type="submit" disabled={busy || !canSubmit || !consent || !question.trim()}>
          {t("Submit", "Aika")}
        </button>
        {!canSubmit && <p>{t("New cases are not being accepted.", "Ba a karɓar sababbin tambayoyi yanzu.")}</p>}
      </form>

      <section className="mr-card">
        <h2>{t("My cases", "Tambayoyina")}</h2>
        {cases.length === 0 && <p>{t("No cases.", "Babu tambayoyi.")}</p>}
        {cases.map((c) => (
          <div key={c.case_id}>
            <button type="button" disabled={busy} onClick={() => run(() => view(c.case_id))}>
              {new Date(c.created_at).toLocaleString()}
            </button>
            <span className="mr-badge">{statusLabel(c.status)}</span>
          </div>
        ))}
      </section>

      {open && (
        <section className="mr-card">
          <p><span className="mr-badge">{statusLabel(open.data.status)}</span></p>
          {open.data.emergency_flag && <EmergencyNotice lang={lang} />}
          {open.data.responses.filter((r) => r.response_text).length === 0 && (
            <p>{t("No human response yet.", "Babu amsar mai dubawa tukuna.")}</p>
          )}
          {open.data.responses.filter((r) => r.response_text).map((r) => (
            <article key={r.id}>
              <strong>{r.source === "patient"
                ? t("Information you provided", "Ƙarin bayanin da ka bayar")
                : t("Human-reviewed response (not AI)", "Amsar da mutum ya duba (ba AI ba)")}</strong>
              <p className="mr-text">{r.response_text}</p>
            </article>
          ))}
          {open.data.status === "awaiting_patient_info" && !open.data.consent_withdrawn_at && (
            <form onSubmit={(event) => {
              event.preventDefault();
              followupRequestId.current ||= crypto.randomUUID().replace(/-/g, "");
              run(async () => {
                await api(`/api/v1/cases/${open.id}/followup`, {
                  method: "POST",
                  body: { request_id: followupRequestId.current, response_text: patientReply },
                });
                setPatientReply("");
                followupRequestId.current = "";
                await view(open.id);
                await load();
              });
            }}>
              <label>
                {t("Provide the requested information", "Bayar da ƙarin bayanin da aka nema")}
                <textarea rows={4} maxLength={4000} required value={patientReply}
                  onChange={(e) => { setPatientReply(e.target.value); followupRequestId.current = ""; }} />
              </label>
              <button type="submit" disabled={busy || !patientReply.trim()}>
                {t("Send information", "Aika bayani")}
              </button>
            </form>
          )}
          {open.data.consent_withdrawn_at ? (
            <p>{t("Consent withdrawn.", "An janye amincewa.")}</p>
          ) : (
            <button type="button" disabled={busy} onClick={() => {
              if (!window.confirm(t("Withdraw consent? This stops review and cannot be undone.",
                "A janye amincewa? Za a dakatar da dubawa kuma ba za a iya mayarwa ba."))) return;
              run(async () => {
                await api(`/api/v1/cases/${open.id}/consent/withdraw`, { method: "POST" });
                await view(open.id);
                await load();
              });
            }}>
              {t("Withdraw consent", "Janye amincewa")}
            </button>
          )}
        </section>
      )}
    </>
  );
}

export default function CasesPage() {
  return (
    <McpaShell title={{ en: "Human review", ha: "Duban mutum" }}>
      {(lang) => <Cases lang={lang} />}
    </McpaShell>
  );
}
