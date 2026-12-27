"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import McpaShell, { Lang } from "@/components/McpaShell";
import { api } from "@/lib/authedApi";
import { ApiError } from "@/lib/bearer";
import "./reviewer.css";

type Item = { case_id: string; status: string; emergency_flag: boolean; created_at: string; assigned: boolean };
type Detail = {
  case_id: string;
  status: string;
  emergency_flag: boolean;
  question_text: string;
  language: string;
  consent_version: string;
  assigned_to_me: boolean;
  allowed_actions: string[];
  responses: { id: string; source: string; action: string; response_text: string | null; created_at: string }[];
};
// Exactly the fields the audit endpoint returns.
type AuditEvent = {
  actor_role: string;
  action: string;
  consent_version: string | null;
  retention_policy_version: string | null;
  from_status: string | null;
  to_status: string;
  safety_attested: boolean | null;
  created_at: string;
};
type Access = "checking" | "allowed" | "signin" | "denied" | "unavailable" | "failed";
type Labels = Record<string, [string, string]>;

const STATUS_LABELS: Labels = {
  submitted: ["Submitted", "An aika"],
  under_review: ["Under review", "Ana dubawa"],
  awaiting_patient_info: ["Awaiting patient information", "Ana jiran bayanin mai tambaya"],
  referral_provided: ["Referral guidance provided (not sent)", "An bayar da jagorar referral (ba a tura ba)"],
  closed: ["Closed", "An rufe"],
  closed_no_review: ["Closed without review", "An rufe ba tare da dubawa ba"],
};
const ACTION_LABELS: Labels = {
  request_information: ["Request more information", "Nemi ƙarin bayani"],
  provide_referral_guidance: ["Give referral guidance (nothing is sent)", "Ba da shawarar inda za a je (ba a aika komai ba)"],
  respond_and_close: ["Respond and close", "Ba da amsa ka rufe"],
  resume_review: ["Resume review", "Ci gaba da dubawa"],
  close: ["Close", "Rufe"],
};
const AUDIT_LABELS: Labels = {
  case_submitted: ["Case submitted", "An aika tambaya"],
  case_viewed: ["Case opened", "An buɗe tambayar"],
  case_assigned: ["Case assigned to reviewer", "An miƙa tambayar ga mai dubawa"],
  consent_withdrawn: ["Consent withdrawn", "An janye amincewa"],
  patient_followup_submitted: ["More information sent", "An aika ƙarin bayani"],
  request_information: ["More information requested", "An nemi ƙarin bayani"],
  provide_referral_guidance: ["Referral guidance recorded (nothing was sent)", "An adana jagorar inda za a je (ba a aika komai ba)"],
  respond_and_close: ["Response recorded and case closed", "An adana amsa kuma an rufe"],
  resume_review: ["Review resumed", "An ci gaba da dubawa"],
  close: ["Case closed", "An rufe tambayar"],
};
const ROLE_LABELS: Labels = {
  owner: ["Patient", "Mai tambaya"],
  reviewer: ["Reviewer", "Mai dubawa"],
};
const NEEDS_TEXT = ["request_information", "provide_referral_guidance", "respond_and_close"];

// Unknown codes are shown as received; no meaning is guessed.
function label(table: Labels, code: string, lang: Lang) {
  return Object.prototype.hasOwnProperty.call(table, code) ? table[code][lang === "ha" ? 1 : 0] : code;
}

function when(value: string, lang: Lang) {
  return new Date(value).toLocaleString(lang === "ha" ? "ha-NG" : "en-GB");
}

const statusOf = (error: unknown) => (error instanceof ApiError ? error.status : 0);

function errorText(status: number, lang: Lang) {
  const messages: Record<number, [string, string]> = {
    404: ["This case is no longer available.", "Wannan tambayar ba ta nan yanzu."],
    409: [
      "That is not allowed now. The case may have changed, or consent may have been withdrawn. Refresh the queue and open it again.",
      "Ba a yarda da wannan yanzu ba. Wataƙila tambayar ta canza, ko an janye amincewa. Sabunta layin ka sake buɗe ta.",
    ],
    422: ["The server did not accept the form. Check your response.", "Sabar ba ta karɓi fom ɗin ba. Duba amsarka."],
    503: ["The service is unavailable. Try again later.", "Sabis ɗin babu shi yanzu. Ka sake gwadawa daga baya."],
  };
  const fallback: [string, string] = [
    "The request failed. Check your connection and try again.",
    "Buƙatar ba ta yi nasara ba. Duba haɗin intanet ka sake gwadawa.",
  ];
  return (messages[status] ?? fallback)[lang === "ha" ? 1 : 0];
}

function Portal({ lang }: { lang: Lang }) {
  const t = (en: string, ha: string) => (lang === "ha" ? ha : en);
  const [access, setAccess] = useState<Access>("checking");
  const [queue, setQueue] = useState<Item[] | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [action, setAction] = useState("");
  const [text, setText] = useState("");
  const [safetyAttested, setSafetyAttested] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<number | null>(null);
  const requestId = useRef("");
  const detailHeading = useRef<HTMLHeadingElement>(null);

  // A 401 or 403 at any point hides everything already loaded.
  const lostAccess = useCallback((status: number) => {
    if (status !== 401 && status !== 403) return false;
    setQueue(null);
    setDetail(null);
    setEvents(null);
    setText("");
    setAccess(status === 401 ? "signin" : "denied");
    return true;
  }, []);

  const run = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      if (!lostAccess(statusOf(e))) setError(statusOf(e));
    } finally {
      setBusy(false);
    }
  }, [lostAccess]);

  const loadQueue = useCallback(async () => {
    const data = await api<{ cases: Item[]; truncated: boolean }>("/api/v1/reviewer/cases");
    setQueue(data.cases);
    setTruncated(data.truncated);
  }, []);

  const checkAccess = useCallback(async () => {
    setAccess("checking");
    try {
      await api("/api/v1/reviewer/me");
    } catch (e) {
      if (!lostAccess(statusOf(e))) setAccess(statusOf(e) === 503 ? "unavailable" : "failed");
      return;
    }
    setAccess("allowed");
    await run(loadQueue);
  }, [lostAccess, run, loadQueue]);

  useEffect(() => {
    checkAccess();
  }, [checkAccess]);

  const openId = detail?.case_id;
  useEffect(() => {
    if (openId) detailHeading.current?.focus();
  }, [openId]);

  async function loadAudit(id: string) {
    setEvents(await api<AuditEvent[]>(`/api/v1/reviewer/cases/${id}/audit`));
  }

  async function select(id: string) {
    setSelected(id);
    setDetail(null);
    setEvents(null);
    setAction("");
    setText("");
    setSafetyAttested(false);
    requestId.current = "";
    setDetail(await api<Detail>(`/api/v1/reviewer/cases/${id}`));
    await loadAudit(id);
  }

  function decide(event: FormEvent) {
    event.preventDefault();
    if (!detail) return;
    // Reused on retry, so a lost response cannot record the decision twice.
    requestId.current ||= crypto.randomUUID().replace(/-/g, "");
    run(async () => {
      await api(`/api/v1/reviewer/cases/${detail.case_id}/decisions`, {
        method: "POST",
        body: {
          request_id: requestId.current,
          action,
          expected_status: detail.status,
          response_text: NEEDS_TEXT.includes(action) ? text || null : null,
          safety_attested: NEEDS_TEXT.includes(action) ? safetyAttested : false,
        },
      });
      await select(detail.case_id);
      await loadQueue();
    });
  }

  if (access !== "allowed") {
    const messages: Record<Exclude<Access, "allowed">, [string, string]> = {
      checking: ["Checking reviewer access...", "Ana duba izinin mai dubawa..."],
      signin: [
        "Your sign-in could not be confirmed. Sign out, then sign in again.",
        "Ba a iya tabbatar da shigarka ba. Fita, sannan ka sake shiga.",
      ],
      denied: [
        "This account does not have reviewer access. Only the authorised reviewer can use this portal. If you have just verified your email, sign out and sign in again.",
        "Wannan asusun ba shi da izinin mai dubawa. Mai dubawa mai izini ne kaɗai zai iya amfani da wannan shafin. Idan yanzu ka tabbatar da imel ɗinka, fita ka sake shiga.",
      ],
      unavailable: [
        "Reviewer access cannot be checked right now. Try again later.",
        "Ba za a iya duba izinin mai dubawa yanzu ba. Ka sake gwadawa daga baya.",
      ],
      failed: [
        "Could not reach the service. Check your connection and try again.",
        "Ba a iya kaiwa ga sabis ɗin ba. Duba haɗin intanet ka sake gwadawa.",
      ],
    };
    return (
      <div className="mr-card">
        <p role={access === "checking" ? "status" : "alert"}>{messages[access][lang === "ha" ? 1 : 0]}</p>
        {access !== "checking" && (
          <button type="button" onClick={() => checkAccess()}>{t("Try again", "Sake gwadawa")}</button>
        )}
      </div>
    );
  }

  return (
    <>
      {error !== null && <p className="mr-emergency" role="alert">{errorText(error, lang)}</p>}
      <p role="status">{busy ? t("Working...", "Ana aiki...") : ""}</p>
      <div className="mr-grid" aria-busy={busy}>
        <section className="mr-card" aria-labelledby="rv-queue">
          <h2 id="rv-queue">{t("Queue", "Layi")}</h2>
          <button type="button" disabled={busy} onClick={() => run(loadQueue)}>
            {t("Refresh", "Sabunta")}
          </button>
          {truncated && <p>{t("Some cases are not shown.", "Ba a nuna wasu ba.")}</p>}
          {queue === null && !busy && <p>{t("The queue has not loaded. Use Refresh.", "Layin bai loda ba. Danna Sabunta.")}</p>}
          {queue?.length === 0 && <p>{t("No open cases.", "Babu buɗaɗɗun tambayoyi.")}</p>}
          <ul className="rv-list">
            {queue?.map((item) => (
              <li key={item.case_id}>
                <button type="button" className="rv-item" disabled={busy}
                  aria-current={item.case_id === selected ? "true" : undefined}
                  onClick={() => run(() => select(item.case_id))}>
                  <span>{when(item.created_at, lang)}</span>
                  <span className="rv-tags">
                    <span className="mr-badge">{label(STATUS_LABELS, item.status, lang)}</span>
                    {item.emergency_flag && <strong>⚠ {t("Emergency flag", "Alamar gaggawa")}</strong>}
                    {item.assigned && <span>{t("Assigned", "An ɗauka")}</span>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        <section aria-label={t("Case details", "Bayanan tambaya")}>
          {!detail && (
            <p className="mr-card">
              {busy && selected
                ? t("Loading the case...", "Ana loda tambayar...")
                : t("Choose a case from the queue.", "Zaɓi tambaya daga layin.")}
            </p>
          )}
          {detail && (
            <>
              <div className="mr-card">
                <h2 ref={detailHeading} tabIndex={-1}>{t("Case", "Tambaya")}</h2>
                {detail.emergency_flag && (
                  <p className="mr-emergency">
                    {t("Possible emergency (keyword match, not clinically validated). No one has been notified.",
                      "Yiwuwar gaggawa (binciken kalmomi, ba a tabbatar da shi a likitance ba). Ba a sanar da kowa ba.")}
                  </p>
                )}
                <p className="rv-tags">
                  <span className="mr-badge">{label(STATUS_LABELS, detail.status, lang)}</span>
                  <span>{t("Language", "Harshe")}: {detail.language === "ha" ? "Hausa" : detail.language === "en" ? "English" : detail.language}</span>
                  <span>{t("Consent version", "Sigar amincewa")}: {detail.consent_version}</span>
                </p>
                <p className="mr-text" lang={detail.language}>{detail.question_text}</p>
                {detail.responses.map((r) => (
                  <div key={r.id} className="rv-entry">
                    <p>
                      <strong>
                        {r.source === "patient"
                          ? t("Information from the patient", "Bayani daga mai tambaya")
                          : label(ACTION_LABELS, r.action, lang)}
                      </strong>
                    </p>
                    {r.response_text && <p className="mr-text">{r.response_text}</p>}
                  </div>
                ))}
                {!detail.assigned_to_me && (
                  <button type="button" disabled={busy} onClick={() => run(async () => {
                    await api(`/api/v1/reviewer/cases/${detail.case_id}/assignment`, { method: "POST" });
                    await select(detail.case_id);
                    await loadQueue();
                  })}>
                    {t("Assign to me", "Ɗauka")}
                  </button>
                )}
                {detail.allowed_actions.length > 0 && (
                  <form onSubmit={decide}>
                    <label>
                      {t("Decision", "Hukunci")}
                      <select required value={action} onChange={(e) => { setAction(e.target.value); setSafetyAttested(false); requestId.current = ""; }}>
                        <option value="">{t("Choose", "Zaɓa")}</option>
                        {detail.allowed_actions.map((a) => (
                          <option key={a} value={a}>{label(ACTION_LABELS, a, lang)}</option>
                        ))}
                      </select>
                    </label>
                    {NEEDS_TEXT.includes(action) && (
                      <>
                        <label>
                          {t("Response shown to the user. Do not diagnose or prescribe.",
                            "Amsar da mai tambaya zai gani. Kada a yi diagnosis ko rubuta magani.")}
                          <textarea rows={6} maxLength={4000} required
                            value={text} onChange={(e) => { setText(e.target.value); requestId.current = ""; }} />
                        </label>
                        <label className="rv-check">
                          <input type="checkbox" checked={safetyAttested}
                            onChange={(e) => { setSafetyAttested(e.target.checked); requestId.current = ""; }} />
                          {t(
                            "I confirm this is healthcare-navigation or laboratory-workflow guidance only. It does not diagnose, prescribe, or replace professional care.",
                            "Na tabbatar wannan jagora ne kan samun kulawar lafiya ko tsarin dakin gwaje-gwaje kawai. Ba ya yin diagnosis, rubuta magani, ko maye gurbin kulawar ƙwararru."
                          )}
                        </label>
                      </>
                    )}
                    <button type="submit" disabled={busy || !action || (NEEDS_TEXT.includes(action) && !safetyAttested)}>
                      {t("Record decision", "Adana hukunci")}
                    </button>
                  </form>
                )}
              </div>

              <div className="mr-card">
                <h2>{t("Audit history", "Tarihin ayyuka")}</h2>
                {events === null && busy && <p>{t("Loading history...", "Ana loda tarihi...")}</p>}
                {events === null && !busy && (
                  <>
                    <p>{t("The history could not be loaded.", "Ba a iya loda tarihin ba.")}</p>
                    <button type="button" onClick={() => run(() => loadAudit(detail.case_id))}>
                      {t("Try again", "Sake gwadawa")}
                    </button>
                  </>
                )}
                {events?.length === 0 && <p>{t("No history recorded.", "Babu tarihin da aka adana.")}</p>}
                <ol className="rv-list">
                  {events?.map((e, i) => (
                    <li key={i} className="rv-entry">
                      <p><strong>{label(AUDIT_LABELS, e.action, lang)}</strong></p>
                      <p>{label(ROLE_LABELS, e.actor_role, lang)}, {when(e.created_at, lang)}</p>
                      <p>
                        {e.from_status && e.from_status !== e.to_status
                          ? `${label(STATUS_LABELS, e.from_status, lang)} → ${label(STATUS_LABELS, e.to_status, lang)}`
                          : `${t("Status", "Matsayi")}: ${label(STATUS_LABELS, e.to_status, lang)}`}
                      </p>
                      <p className="rv-meta">
                        {e.consent_version && <span>{t("Consent", "Amincewa")}: {e.consent_version}. </span>}
                        {e.retention_policy_version && <span>{t("Retention policy", "Dokar ajiya")}: {e.retention_policy_version}. </span>}
                        {e.safety_attested && <span>{t("Safety statement confirmed.", "An tabbatar da bayanin kariya.")}</span>}
                      </p>
                    </li>
                  ))}
                </ol>
              </div>
            </>
          )}
        </section>
      </div>
    </>
  );
}

export default function ReviewerPage() {
  return (
    <McpaShell
      title={{ en: "Reviewer portal", ha: "Shafin mai dubawa" }}
      allowRegistration={false}
      signInNote={{
        en: "Sign in with the authorised reviewer account. Reviewer accounts cannot be created here.",
        ha: "Shiga da asusun mai dubawa mai izini. Ba za a iya buɗe asusun mai dubawa a nan ba.",
      }}
    >
      {(lang) => <Portal lang={lang} />}
    </McpaShell>
  );
}
