"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { askCarePath, CPAResponse } from "@/lib/api";
import Link from "next/link";

type Language = "en" | "ha";

type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  text: string;
  result?: CPAResponse;
};

const prompts = {
  en: [
    "How do I prepare for a laboratory test?",
    "Where can I get information about FBS?",
    "Help me understand a laboratory workflow.",
    "I need help navigating hospital services.",
  ],
  ha: [
    "Yaya zan shirya kafin gwajin laboratory?",
    "Ina son bayani game da gwajin FBS.",
    "Ka taimaka min fahimtar tsarin laboratory.",
    "Ina buƙatar taimako wajen gano sassan asibiti.",
  ],
};

export default function Home() {
  const [language, setLanguage] = useState<Language>("en");
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  const isHausa = language === "ha";

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  async function handleSubmit(
    event?: FormEvent<HTMLFormElement>,
    text?: string
  ) {
    event?.preventDefault();

    const submittedQuestion = (text ?? question).trim();

    if (!submittedQuestion || loading || submittedQuestion.length < 2) {
      return;
    }

    if (submittedQuestion.length > 500) {
      return;
    }

    const userMessage: ChatMessage = {
      id: Date.now(),
      role: "user",
      text: submittedQuestion,
    };

    setMessages((previous) => [...previous, userMessage]);
    setQuestion("");
    setLoading(true);

    try {
      const result = await askCarePath(submittedQuestion);

      setMessages((previous) => [
        ...previous,
        {
          id: Date.now() + 1,
          role: "assistant",
          text: result.answer,
          result,
        },
      ]);
    } catch (error) {
      const errorMessage =
        error instanceof Error ? error.message : "Unexpected error";

      setMessages((previous) => [
        ...previous,
        {
          id: Date.now() + 1,
          role: "assistant",
          text: isHausa
            ? "Ba a iya haɗuwa da sabis ɗin M-CPA a yanzu. Ka sake gwadawa bayan ɗan lokaci."
            : "M-CPA could not connect to the service right now. Please try again shortly.",
        },
      ]);

      console.error("M-CPA request failed:", errorMessage);
    } finally {
      setLoading(false);
    }
  }

  function clearConversation() {
    if (!loading) {
      setMessages([]);
    }
  }

  function statusLabel(status: CPAResponse["status"]) {
    const labels = {
      en: {
        success: "Response received",
        not_found: "Information unavailable",
        blocked: "Safety restriction",
        needs_human: "Human assistance recommended",
      },
      ha: {
        success: "An samu amsa",
        not_found: "Ba a samu bayanin ba",
        blocked: "An dakatar saboda kariyar lafiya",
        needs_human: "Ana buƙatar taimakon ƙwararre",
      },
    };

    return labels[language][status];
  }

  function sourceLabel(source: CPAResponse["source"]) {
    const labels = {
      firestore: "Verified Knowledge Base",
      vector: "Knowledge Retrieval",
      safety_guard: "Safety System",
      system: "System Response",
    };

    return labels[source];
  }

  return (
    <main className="mcp-shell">
      <header className="mcp-header">
        <div className="mcp-header-inner">
          <button
            type="button"
            className="mcp-menu-button"
            aria-label={mobileMenuOpen ? "Close menu" : "Open menu"}
            aria-expanded={mobileMenuOpen}
            aria-controls="mcp-mobile-sidebar"
            onClick={() => setMobileMenuOpen((open) => !open)}
          >
            <span />
            <span />
            <span />
          </button>
          <a href="/" className="mcp-brand" aria-label="M-CPA home">
            <div className="mcp-brand-mark">
              <span>+</span>
            </div>
            <div>
              <div className="mcp-brand-name">M-CPA</div>
              <div className="mcp-brand-caption">
                MED CAREPATH ASSISTANT
              </div>
            </div>
          </a>
<div className="mcp-header-actions">
            <Link href="/cases" style={{ color: "#0D9488", fontWeight: 600 }}>
              {isHausa ? "Duban mutum" : "Human review"}
            </Link>
            <div className="mcp-service-status">
              <span className="mcp-status-dot" />
              {isHausa ? "Taimakon lafiya" : "Healthcare assistance"}
            </div>

            <div className="mcp-language-switch">
              <button
                type="button"
                className={language === "en" ? "active" : ""}
                onClick={() => setLanguage("en")}
              >
                EN
              </button>
              <button
                type="button"
                className={language === "ha" ? "active" : ""}
                onClick={() => setLanguage("ha")}
              >
                HA
              </button>
            </div>
          </div>
        </div>
      </header>

      <div className="mcp-layout">
        {mobileMenuOpen && (
          <button
            type="button"
            className="mcp-sidebar-overlay"
            aria-label={isHausa ? "Rufe menu" : "Close menu"}
            onClick={() => setMobileMenuOpen(false)}
          />
        )}
        <aside
          id="mcp-mobile-sidebar"
          className={`mcp-sidebar ${mobileMenuOpen ? "is-open" : ""}`}
        >
          <div>
            <p className="mcp-side-label">
              {isHausa ? "AYYUKAN CAREPATH" : "CAREPATH SERVICES"}
            </p>

            <button
              type="button"
              className="mcp-side-link selected"
              onClick={() => {
                clearConversation();
                setMobileMenuOpen(false);
              }}
            >
              <span className="mcp-side-icon">✳️</span>
              {isHausa ? "Tattaunawa da M-CPA" : "Ask M-CPA"}
            </button>

            <div className="mcp-side-link">
              <span className="mcp-side-icon">⌬</span>
              {isHausa ? "Ayyukan Laboratory" : "Laboratory Services"}
            </div>

            <div className="mcp-side-link">
              <span className="mcp-side-icon">▣</span>
              {isHausa ? "Bayanin Gwaje-gwaje" : "Test Information"}
            </div>

            <div className="mcp-side-link">
              <span className="mcp-side-icon">⌖</span>
              {isHausa ? "Neman Sashen Asibiti" : "Find a Hospital Unit"}
            </div>

            <div className="mcp-side-link">
              <span className="mcp-side-icon">♡</span>
              {isHausa ? "Jagorancin Asibiti" : "Hospital Navigation"}
            </div>
          </div>

          <div className="mcp-sidebar-note">
            <div className="mcp-note-icon">i</div>
            <strong>
              {isHausa ? "Muhimmin bayani" : "Important notice"}
            </strong>
            <p>
              {isHausa
                ? "M-CPA yana taimakawa wajen samun bayanai da jagoranci. Ba ya maye gurbin likita ko ƙwararren ma'aikacin lafiya."
                : "M-CPA provides information and navigation support. It does not replace a qualified healthcare professional."}
            </p>
          </div>
        </aside>

        <section className="mcp-workspace">
          <div className="mcp-workspace-heading">
            <div>
              <p className="mcp-eyebrow">
                {isHausa ? "JAGORANCIN LAFIYA MAI SAUKI" : "SMART HEALTHCARE NAVIGATION"}
              </p>
              <h1>
                {isHausa
                  ? "Barka da zuwa M-CPA"
                  : "Welcome to Med CarePath"}
              </h1>
              <p className="mcp-heading-description">
                {isHausa
                  ? "Tambayi tambayoyi game da gwaje-gwajen laboratory, tsarin aiki da jagorancin ayyukan asibiti."
                  : "Ask questions about laboratory tests, workflows and navigating healthcare services."}
              </p>
            </div>

            <button
              type="button"
              className="mcp-clear-button"
              onClick={clearConversation}
              disabled={messages.length === 0 || loading}
            >
              {isHausa ? "Goge tattaunawa" : "Clear conversation"}
            </button>
          </div>

          <div className="mcp-chat-panel">
            {messages.length === 0 ? (
              <div className="mcp-welcome">
                <div className="mcp-welcome-icon">
                  <span>+</span>
                </div>

                <h2>
                  {isHausa
                    ? "Ta yaya zan taimaka maka?"
                    : "How can I help you today?"}
                </h2>

                <p>
                  {isHausa
                    ? "Za ka iya fara da ɗaya daga cikin tambayoyin nan."
                    : "Choose a suggested question or type your own below."}
                </p>

                <div className="mcp-prompt-grid">
                  {prompts[language].map((prompt) => (
                    <button
                      type="button"
                      className="mcp-prompt-card"
                      key={prompt}
                      onClick={() => handleSubmit(undefined, prompt)}
                      disabled={loading}
                    >
                      <span className="mcp-prompt-arrow">↗️</span>
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="mcp-message-list">
                {messages.map((message) => (
                  <article
                    className={`mcp-message ${message.role}`}
                    key={message.id}
                  >
                    <div className="mcp-message-avatar">
                      {message.role === "user" ? "U" : "+"}
                    </div>

                    <div className="mcp-message-content">
                      <div className="mcp-message-author">
                        {message.role === "user"
                          ? isHausa
                            ? "Kai"
                            : "You"
                          : "M-CPA"}
                      </div>

                      <div className="mcp-message-text">
                        {message.text}
                      </div>

                      {message.result && (
                        <div className="mcp-result-meta">
                          <span className={`mcp-result-status ${message.result.status}`}>
                            {statusLabel(message.result.status)}
                          </span>

                          <span className="mcp-result-source">
                            {sourceLabel(message.result.source)}
                          </span>

                          {message.result.verified && (
                            <span className="mcp-verified">
                              ✓ {isHausa ? "An tabbatar da tushe" : "Verified source"}
                            </span>
                          )}
                        </div>
                      )}
{message.result?.needs_human && (
                        <div className="mcp-human-notice">
                          <strong>
                            {isHausa
                              ? "Ana buƙatar ƙwararren ma'aikacin lafiya"
                              : "Professional assistance recommended"}
                          </strong>
                          <p>
                            {isHausa
                              ? "Tuntuɓi likita ko je cibiyar lafiya domin samun taimakon da ya dace."
                              : "Please contact a qualified healthcare professional or visit a healthcare facility for appropriate assistance."}
                          </p>
                        </div>
                      )}
                    </div>
                  </article>
                ))}

                {loading && (
                  <div className="mcp-typing">
                    <div className="mcp-message-avatar">+</div>
                    <div>
                      <div className="mcp-message-author">M-CPA</div>
                      <div className="mcp-typing-indicator">
                        <span />
                        <span />
                        <span />
                      </div>
                    </div>
                  </div>
                )}

                <div ref={bottomRef} />
              </div>
            )}
          </div>

          <div className="mcp-composer-area">
            <form
              className="mcp-composer"
              onSubmit={(event) => handleSubmit(event)}
            >
              <textarea
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                placeholder={
                  isHausa
                    ? "Rubuta tambayarka a nan..."
                    : "Ask M-CPA anything about healthcare navigation..."
                }
                rows={2}
                maxLength={500}
                disabled={loading}
                onKeyDown={(event) => {
                  if (
                    event.key === "Enter" &&
                    !event.shiftKey &&
                    !event.nativeEvent.isComposing
                  ) {
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
              />

              <div className="mcp-composer-footer">
                <span className="mcp-input-hint">
                  {isHausa
                    ? "Matsakaicin haruffa 500"
                    : "Maximum 500 characters"}
                  {" · "}
                  {question.length}/500
                </span>

                <button
                  type="submit"
                  className="mcp-send-button"
                  disabled={loading || question.trim().length < 2}
                >
                  {loading
                    ? isHausa
                      ? "Ana aikawa..."
                      : "Sending..."
                    : isHausa
                      ? "Aika tambaya"
                      : "Send question"}
                  <span>↑</span>
                </button>
              </div>
            </form>

            <p className="mcp-disclaimer">
              {isHausa
                ? "M-CPA ba ya yin diagnosis ko rubuta magani. Kada a yi amfani da shi a madadin kulawar gaggawa."
                : "M-CPA does not diagnose conditions or prescribe medication. Do not use it as a substitute for emergency care."}
            </p>
          </div>
        </section>
      </div>

      <footer className="mcp-footer">
        <span>© {new Date().getFullYear()} Med CarePath Assistant</span>
        <span>
          {isHausa
            ? "An gina shi domin sauƙaƙa samun bayanan lafiya."
            : "Building better access to healthcare information."}
        </span>
      </footer>
    </main>
  );
}
