import type { Metadata } from "next";
import "./globals.css";
import LanguageProvider from "@/components/LanguageProvider";

export const metadata: Metadata = {
  title: "M-CPA | Med CarePath Assistant",
  description:
    "Bilingual Hausa and English healthcare information and navigation assistant.",
  applicationName: "Med CarePath Assistant",
  keywords: [
    "M-CPA",
    "Med CarePath Assistant",
    "Healthcare Navigation",
    "Medical Laboratory",
    "Hausa Healthcare",
  ],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>
        <LanguageProvider>{children}</LanguageProvider>
      </body>
    </html>
  );
}
