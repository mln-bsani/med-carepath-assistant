"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLanguage } from "@/components/LanguageProvider";
import { useIsAdmin } from "@/lib/useIsAdmin";

type Item = {
  icon: string;
  en: string;
  ha: string;
  href?: string;
  state?: "soon";
};

const ITEMS: Item[] = [
  { icon: "✳️", en: "AI Assistant", ha: "Mataimakin AI", href: "/" },
  { icon: "▣", en: "My Cases", ha: "Tambayoyina", href: "/cases" },
  { icon: "✓", en: "Reviewer Portal", ha: "Shafin mai dubawa", href: "/reviewer" },
  { icon: "⌬", en: "Laboratory Intelligence", ha: "Bayanan Laboratory", state: "soon" },
  { icon: "⌖", en: "Facility Navigation", ha: "Jagorancin Asibiti", state: "soon" },
];

// Added only after the backend confirms admin access.
const ADMIN_ITEM: Item = { icon: "⚙", en: "Admin Portal", ha: "Shafin gudanarwa", href: "/admin" };

const STATES = {
  soon: { en: "Coming soon", ha: "Yana zuwa" },
};

export default function AppNav({
  onNavigate,
  onCurrent,
}: {
  onNavigate?: () => void;
  // When given, the current page's entry becomes a button running this action.
  onCurrent?: () => void;
}) {
  const pathname = usePathname();
  const { lang } = useLanguage();
  const isAdmin = useIsAdmin();
  const items = isAdmin ? [...ITEMS, ADMIN_ITEM] : ITEMS;

  return (
    <nav className="mcpa-nav" aria-label={lang === "ha" ? "Babban menu" : "Main navigation"}>
      {items.map((item) => {
        const content = (
          <>
            <span className="mcp-side-icon" aria-hidden="true">{item.icon}</span>
            <span>{item[lang]}</span>
          </>
        );

        if (!item.href) {
          return (
            <span key={item.en} className="mcp-side-link mcpa-disabled" aria-disabled="true">
              {content}
              <span className="mcpa-nav-badge">{STATES[item.state ?? "soon"][lang]}</span>
            </span>
          );
        }

        const current = pathname === item.href;
        const className = current ? "mcp-side-link selected" : "mcp-side-link";

        if (current && onCurrent) {
          return (
            <button key={item.href} type="button" className={className} aria-current="page"
              onClick={() => { onCurrent(); onNavigate?.(); }}>
              {content}
            </button>
          );
        }

        return (
          <Link key={item.href} href={item.href} className={className}
            aria-current={current ? "page" : undefined} onClick={onNavigate}>
            {content}
          </Link>
        );
      })}
    </nav>
  );
}
