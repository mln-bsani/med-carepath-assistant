"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import McpaShell, { Lang } from "@/components/McpaShell";
import { api } from "@/lib/authedApi";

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
  responses: { id: string; action: string; response_text: string | null; created_at: string }[];
};
type Event = { actor_role: string; action: string; consent_version: string | null; retention_policy_version: string | null; from_status: string | null; to_status: string; safety_attested: boolean | null; created_at: string };

const STATUS_LABELS: Record<string, [string, string]> = {
  submitted: ["Submitted", "An aika"],
  under_review: ["Under review", "Ana dubawa"],
  awaiting_patient_info: ["Awaiting patient information", "Ana jiran bayanin mai tambaya"],
  referral_provided: ["Referral guidance provided (not sent)", "An bayar da jagorar referral (ba a tura ba)"],
  closed: ["Closed", "An rufe"],
  closed_no_review: ["Closed without review", "An rufe ba tare da dubawa ba"],
};
const LABELS: Record<string, [string, string]> = {
  case_submitted: ["Case submitted", "An aika buƙata"],
  case_assigned: ["Reviewer assigned", "An sanya mai dubawa"],
  consent_withdrawn: ["Patient withdrew consent", "Mai tambaya ya janye amincewa"],
  case_viewed: ["Case opened by reviewer", "Mai dubawa ya buɗe buƙata"],
  patient_followup_submitted: ["Patient sent additional information", "Mai tambaya ya aika ƙarin bayani"],
  patient_followup: ["Patient provided information", "Bayanin da mai tambaya ya bayar"],
  request_information: ["Request more information", "Nemi ƙarin bayani"],
  provide_referral_guidance: ["Give referral guidance (nothing is sent)", "Ba da shawarar inda za a je (ba a aika komai ba)"],
  respond_and_close: ["Respond and close", "Ba da amsa ka rufe"],
  resume_review: ["Resume review", "Ci gaba da dubawa"],
  close: ["Close", "Rufe"],
};
const NEEDS_TEXT = ["request_information", "provide_referral_guidance", "respond_and_close"];

function Portal({ lang }: { lang: Lang }) {
  const t = (en: string, ha: string) => (lang === "ha" ? ha : en);
  const [allowed, setAllowed] = useState(false);
  const [queue, setQueue] = useState<Item[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [events, setEvents] = useState<Event[]>([]);
  const [action, setAction] = useState("");
  const [text, setText] = useState("");
  const [safetyAttested, setSafetyAttested] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef("");

  const run = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  }, []);

  const loadQueue = useCallback(async () => {
    const data = await api<{ cases: Item[]; truncated: boolean }>("/api/v1/reviewer/cases");
    setQueue(data.cases);
    setTruncated(data.truncated);
  }, []);

  useEffect(() => {
    run(async () => {
      await api("/api/v1/reviewer/me");
      setAllowed(true);
      await loadQueue();
    });
  }, [run, loadQueue]);

  function reset() {
    setAction("");
    setText("");
    setSafetyAttested(false);
    requestId.current = "";
  }

  async function select(id: string) {
    setDetail(null);
    reset();
    setDetail(await api<Detail>(`/api/v1/reviewer/cases/${id}`));
    setEvents(await api<Event[]>(`/api/v1/reviewer/cases/${id}/audit`));
  }

  if (!allowed) return <p role="status">{error || t("Checking access...", "Ana duba izini...")}</p>;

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
          response_text: action === "resume_review" ? null : text || null,
          safety_attested: NEEDS_TEXT.includes(action) ? safetyAttested : false,
        },
      });
      await select(detail.case_id);
      await loadQueue();
    });
  }

  return (
    <>
      {error && <p role="alert">{error}</p>}
      <div className="mr-grid">
        <section className="mr-card">
          <h2>{t("Queue", "Layi")}</h2>
          <button type="button" disabled={busy} onClick={() => run(loadQueue)}>
            {t("Refresh", "Sabunta")}
          </button>
          {truncated && <p>{t("Some cases are not shown.", "Ba a nuna wasu ba.")}</p>}
          {queue.length === 0 && <p>{t("No open cases.", "Babu buɗaɗɗun tambayoyi.")}</p>}
          {queue.map((item) => (
            <div key={item.case_id}>
              <button type="button" disabled={busy} onClick={() => run(() => select(item.case_id))}>
                {new Date(item.created_at).toLocaleString()}
              </button>
              <span className="mr-badge">{STATUS_LABELS[item.status]?.[lang === "ha" ? 1 : 0] ?? item.status}</span>
              {item.emergency_flag && <strong> ⚠ {t("Emergency flag", "Alamar gaggawa")}</strong>}
              {item.assigned && <span> ✓ {t("Assigned", "An ɗauka")}</span>}
            </div>
          ))}
        </section>

        {detail && (
          <section>
            <div className="mr-card">
              {detail.emergency_flag && (
                <p className="mr-emergency">
                  {t("Possible emergency (keyword match, not clinically validated). No one has been notified.",
                    "Yiwuwar gaggawa (binciken kalmomi, ba a tabbatar da shi a likitance ba). Ba a sanar da kowa ba.")}
                </p>
              )}
              <p><span className="mr-badge">{STATUS_LABELS[detail.status]?.[lang === "ha" ? 1 : 0] ?? detail.status}</span> {detail.language} · {detail.consent_version}</p>
              <p className="mr-text" lang={detail.language}>{detail.question_text}</p>
              {detail.responses.map((r) => (
                <p key={r.id} className="mr-text">
                  <strong>{LABELS[r.action]?.[lang === "ha" ? 1 : 0]}</strong>
                  {"\n"}{r.response_text}
                </p>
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
                        <option key={a} value={a}>{LABELS[a]?.[lang === "ha" ? 1 : 0] ?? a}</option>
                      ))}
                    </select>
                  </label>
                  {action && NEEDS_TEXT.includes(action) && (
                    <label>
                      {t("Response shown to the user. Do not diagnose or prescribe.",
                        "Amsar da mai tambaya zai gani. Kada a yi diagnosis ko rubuta magani.")}
                      <textarea rows={6} maxLength={4000} required={NEEDS_TEXT.includes(action)}
                        value={text} onChange={(e) => { setText(e.target.value); requestId.current = ""; }} />
                    </label>
                  )}
                  {action && NEEDS_TEXT.includes(action) && (
                    <label>
                      <input type="checkbox" checked={safetyAttested}
                        onChange={(e) => { setSafetyAttested(e.target.checked); requestId.current = ""; }} />
                      {" "}{t(
                        "I confirm this is healthcare-navigation or laboratory-workflow guidance only. It does not diagnose, prescribe, or replace professional care.",
                        "Na tabbatar wannan jagora ne kan samun kulawar lafiya ko tsarin dakin gwaje-gwaje kawai. Ba ya yin diagnosis, rubuta magani, ko maye gurbin kulawar ƙwararru."
                      )}
                    </label>
                  )}
                  <button type="submit" disabled={busy || !action || (NEEDS_TEXT.includes(action) && !safetyAttested)}>
                    {t("Record decision", "Adana hukunci")}
                  </button>
                </form>
              )}
            </div>
            <div className="mr-card">
              <h2>{t("Audit history", "Tarihin ayyuka")}</h2>
              {events.map((e, i) => (
                <p key={i}>
                  {new Date(e.created_at).toLocaleString()} · {e.actor_role} · {e.action} · {e.from_status ?? "—"} → {e.to_status}{e.consent_version ? ` · consent ${e.consent_version}` : ""}{e.safety_attested ? " · safety confirmed" : ""}
                </p>
              ))}
            </div>
          </section>
        )}
      </div>
    </>
  );
}

export default function ReviewerPage() {
  return (
    <McpaShell title={{ en: "Reviewer portal", ha: "Shafin mai dubawa" }}>
      {(lang) => <Portal lang={lang} />}
    </McpaShell>
  );
}
