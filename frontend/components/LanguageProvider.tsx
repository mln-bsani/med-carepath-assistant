"use client";

import { createContext, ReactNode, useContext, useEffect, useState } from "react";

export type Lang = "en" | "ha";

const LanguageContext = createContext<{ lang: Lang; setLang: (lang: Lang) => void } | null>(null);

// Held in memory only: it follows client-side navigation and resets on reload.
export default function LanguageProvider({ children }: { children: ReactNode }) {
  const [lang, setLang] = useState<Lang>("en");

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  return <LanguageContext.Provider value={{ lang, setLang }}>{children}</LanguageContext.Provider>;
}

export function useLanguage() {
  const context = useContext(LanguageContext);
  if (!context) throw new Error("useLanguage requires LanguageProvider.");
  return context;
}
